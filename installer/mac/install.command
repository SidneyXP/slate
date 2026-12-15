#!/bin/bash
# Slate for macOS - установка без root ("двойной клик" в Finder).
#
# Что делает (идемпотентно: повторный запуск = обновление кода, runtime-state
# сохраняется):
#   1) копирует код Slate (monitor/ + web/) в ~/Applications/Slate;
#   2) ставит pinned-рантайм (llama.cpp Metal, Python astral, Strata control)
#      через scripts/fetch-runtime.py: SHA256-проверка, tar.gz;
#   3) пишет python.path и генерирует slate-run.sh;
#   4) ставит LaunchAgent ~/Library/LaunchAgents/org.slate.panel.plist
#      (RunAtLoad=true, KeepAlive=false) и загружает его.
#
# Запуск из терминала:  ./install.command [--no-load] [--with-tray]
#   --no-load    поставить/обновить, но не запускать панель сейчас.
#   --with-tray  дополнительно поставить menu-bar трей (org.slate.tray):
#                требует pystray+pyobjc+Pillow+psutil в pinned Python; кладёт
#                llama-tray.py и tray-icon.png в каталог установки.
#
# Обновление: запустить этот же файл ещё раз. Удаление: uninstall.command.
set -eu

SRC="$(cd "$(dirname "$0")" && pwd)"
SLATE_HOME="${SLATE_HOME:-$HOME/Applications/Slate}"
PYTHON_ENTRY="$SLATE_HOME/python.path"
LAUNCH_AGENT="$HOME/Library/LaunchAgents/org.slate.panel.plist"
LABEL="org.slate.panel"
TRAY_AGENT="$HOME/Library/LaunchAgents/org.slate.tray.plist"
TRAY_LABEL="org.slate.tray"
DO_LOAD=1
WITH_TRAY=0
for arg in "$@"; do
  case "$arg" in
    --no-load) DO_LOAD=0 ;;
    --with-tray) WITH_TRAY=1 ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "Неизвестный аргумент: $arg" >&2; exit 2 ;;
  esac
done

say() { printf '[slate-install] %s\n' "$*"; }
die() { printf '[slate-install] ОШИБКА: %s\n' "$*" >&2; exit 1; }

# --- 0. sanity ---------------------------------------------------------------
[ "$(uname -s)" = "Darwin" ] || die "install.command рассчитан на macOS (uname: $(uname -s))"
if [ "$(id -u)" -eq 0 ]; then
  die "не запускайте установку от root/sudo: Slate ставится в ваш ~/Applications. \
Запустите install.command обычным пользователем (двойной клик)."
fi
[ -d "$SRC/monitor" ] || die "рядом с install.command нет monitor/ — распакуйте DMG целиком"
[ -f "$SRC/scripts/fetch-runtime.py" ] || die "нет scripts/fetch-runtime.py — повреждён DMG"
[ -f "$SRC/installer/pins-mac.json" ] || die "нет installer/pins-mac.json — повреждён DMG"

ARCH="$(uname -m)"
case "$ARCH" in
  arm64) PIN_ARCH="arm64" ;;
  x86_64) PIN_ARCH="x64" ;;
  *) die "неизвестная архитектура $ARCH (ожидались arm64/x86_64)" ;;
esac

# Загрузчик для fetch-runtime.py: системный python3 (Xcode CLT). Сам рантайм
# Slate — отдельный pinned Python из astral, качается на шаге 2.
BOOT_PY=""
for cand in "$(command -v python3 2>/dev/null || true)" /usr/bin/python3; do
  if [ -n "$cand" ] && [ -x "$cand" ]; then BOOT_PY="$cand"; break; fi
done
[ -n "$BOOT_PY" ] || die "нужен python3 для установщика: xcode-select --install (или поставьте Python 3.9+)"

say "Slate -> $SLATE_HOME (arch: $PIN_ARCH)"
mkdir -p "$SLATE_HOME"/{bin,tools,runtime,models,logs,installer}

# --- 1. остановить старую панель, чтобы не держала старые .py ----------------
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl unload "$LAUNCH_AGENT" >/dev/null 2>&1 || true

# --- 2. код: зеркало monitor/ без runtime-state ------------------------------
# state-файлы (settings/state/provider/...) и логи живут в monitor/ исторически:
# --exclude не даёт --delete их стереть, остальное (код/web) обновляется точно.
if command -v rsync >/dev/null 2>&1; then
  rsync -a --delete \
    --exclude 'slate.settings.json' --exclude 'slate.state.json' \
    --exclude 'model-settings.json' --exclude 'provider.json' \
    --exclude 'components-state.json' --exclude 'update-backup.json' \
    --exclude 'update-argv.json' --exclude 'fit-results.json' \
    --exclude 'fit-results.md' --exclude '*.log' --exclude '*.out' \
    --exclude '*.out.old' --exclude '*.jsonl' --exclude '*.bat' \
    --exclude '*.ini' --exclude '*.lock' --exclude '__pycache__' \
    "$SRC/monitor/" "$SLATE_HOME/monitor/"
else
  mkdir -p "$SLATE_HOME/monitor"
  cp -R "$SRC/monitor/." "$SLATE_HOME/monitor/"
fi
for extra in LICENSE NOTICE; do
  [ -f "$SRC/$extra" ] && cp "$SRC/$extra" "$SLATE_HOME/$extra"
done
cp "$SRC/installer/pins-mac.json" "$SLATE_HOME/installer/pins-mac.json"
say "код обновлён (runtime-state не тронут)"

# --- 3. pinned-рантайм: python/llama/strata, SHA256 ---------------------------
OFFLINE_ARGS=""
[ -n "${SLATE_OFFLINE_DIR:-}" ] && OFFLINE_ARGS="--offline-dir $SLATE_OFFLINE_DIR"
say "ставлю рантайм по пинам (python, PrismML, upstream llama.cpp, strata)…"
# shellcheck disable=SC2086
"$BOOT_PY" "$SRC/scripts/fetch-runtime.py" \
  --install-dir "$SLATE_HOME" \
  --pins "$SRC/installer/pins-mac.json" \
  --platform darwin --arch "$PIN_ARCH" \
  --components prism,upstream,python,strata $OFFLINE_ARGS

PY="$("$BOOT_PY" "$SRC/scripts/fetch-runtime.py" --install-dir "$SLATE_HOME" \
      --platform darwin --print-python)"
[ -x "$PY" ] || die "Python-рантайм не найден/не исполняемый: $PY"
printf '%s\n' "$PY" > "$PYTHON_ENTRY"
say "python.path -> $PY"

# --- 3.5 psutil в pinned Python ------------------------------------------------
# Без psutil аппаратная статистика панели (CPU/RAM) нулевая, а вердикты
# каталога «влезает ли квант» всегда «слишком велика». Best-effort: без сети
# установка продолжается с предупреждением.
if "$PY" -c "import psutil" >/dev/null 2>&1; then
  say "psutil уже есть в pinned Python"
else
  say "ставлю psutil в pinned Python (аппаратная статистика панели)…"
  if "$PY" -m pip install --quiet psutil; then
    say "psutil установлен"
  else
    say "ПРЕДУПРЕЖДЕНИЕ: psutil не установлен — CPU/RAM в панели будут нулевыми, проверьте сеть и повторите"
  fi
fi

# --- 4. slate-run.sh ---------------------------------------------------------
RUN_SH="$SLATE_HOME/slate-run.sh"
cat > "$RUN_SH" <<EOF
#!/bin/bash
# Сгенерировано installer/mac/install.command: не редактировать вручную.
SLATE_HOME="$SLATE_HOME"
cd "\$SLATE_HOME/monitor" || exit 1
mkdir -p "\$SLATE_HOME/logs"
LOG="\$SLATE_HOME/logs/slate.out"
if [ -f "\$LOG" ] && [ "\$(wc -c < "\$LOG")" -gt 524288 ]; then mv "\$LOG" "\$LOG.old"; fi
echo "==== \$(date) ====" >> "\$LOG"
exec "$PY" -u slate.py --port 8090 --upstream 127.0.0.1:8082 "\$@" >> "\$LOG" 2>&1
EOF
chmod +x "$RUN_SH"
say "slate-run.sh готов"

# --- 5. LaunchAgent ----------------------------------------------------------
mkdir -p "$HOME/Library/LaunchAgents"
ESC_HOME="$(printf '%s' "$SLATE_HOME" | sed -e 's/[&|]/\\&/g')"
sed -e "s|__SLATE_HOME__|$ESC_HOME|g" \
  "$SRC/installer/mac/org.slate.panel.plist.tpl" > "$LAUNCH_AGENT"
plutil -lint "$LAUNCH_AGENT" >/dev/null || die "plist не прошёл plutil -lint: $LAUNCH_AGENT"
if [ "$DO_LOAD" -eq 1 ]; then
  launchctl load -w "$LAUNCH_AGENT" || die "launchctl load не удался: $LAUNCH_AGENT"
  say "LaunchAgent загружен: $LABEL (Slate: http://127.0.0.1:8090/)"
else
  say "LaunchAgent записан, но не загружен (--no-load)"
fi

# --- 6. опциональный menu-bar трей (--with-tray) -----------------------------
# Зависимости ставятся в pinned Python (не в системный python3):
#   pystray + pyobjc-framework-Cocoa + pyobjc-framework-Quartz + Pillow + psutil.
# psutil нужен трею для проверки владельца процесса (кого можно останавливать).
# Без них CLI трея (--start-stack и т.п.) работает, иконка в menu bar - нет.
if [ "$WITH_TRAY" -eq 1 ]; then
  say "проверяю зависимости трея (pystray, pyobjc, Pillow, psutil)…"
  if ! "$PY" -c "import pystray, PIL, psutil, objc, Cocoa, Quartz" >/dev/null 2>&1; then
    say "в pinned Python нет зависимостей трея. Установите:"
    say "  \"$PY\" -m pip install pystray pyobjc-framework-Cocoa pyobjc-framework-Quartz Pillow psutil"
    die "--with-tray: трей не установлен (подробности: installer/mac/README.md)"
  fi
  [ -f "$SRC/llama-tray.py" ] || die "в DMG нет llama-tray.py — пересоберите образ"
  cp "$SRC/llama-tray.py" "$SLATE_HOME/llama-tray.py"
  ICON_PY=""
  for cand in "$SRC/installer/mac/make-icon.py" "$SRC/installer/make-icon.py"; do
    if [ -f "$cand" ]; then ICON_PY="$cand"; break; fi
  done
  if [ -n "$ICON_PY" ]; then
    "$PY" "$ICON_PY" --out "$SLATE_HOME/tray-icon.png" \
      || say "иконка не сгенерирована — трей нарисует её сам через Pillow"
  fi
  ESC_PY="$(printf '%s' "$PY" | sed -e 's/[&|]/\\&/g')"
  launchctl bootout "gui/$(id -u)/$TRAY_LABEL" >/dev/null 2>&1 || true
  launchctl unload "$TRAY_AGENT" >/dev/null 2>&1 || true
  cat > "$TRAY_AGENT" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$TRAY_LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$ESC_PY</string>
    <string>$ESC_HOME/llama-tray.py</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$ESC_HOME</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>SLATE_HOME</key>
    <string>$ESC_HOME</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <false/>
  <key>StandardOutPath</key>
  <string>$ESC_HOME/logs/tray-launchd.out</string>
  <key>StandardErrorPath</key>
  <string>$ESC_HOME/logs/tray-launchd.err</string>
  <key>ProcessType</key>
  <string>Interactive</string>
</dict>
</plist>
EOF
  plutil -lint "$TRAY_AGENT" >/dev/null || die "plist трея не прошёл plutil -lint: $TRAY_AGENT"
  if [ "$DO_LOAD" -eq 1 ]; then
    launchctl load -w "$TRAY_AGENT" || die "launchctl load трея не удался: $TRAY_AGENT"
    say "трей загружен: $TRAY_LABEL (menu bar, автозапуск при логине)"
  else
    say "LaunchAgent трея записан, но не загружен (--no-load)"
  fi
fi
say "готово. Обновление — этот же файл, удаление — uninstall.command"