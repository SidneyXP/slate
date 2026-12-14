#!/bin/bash
# Slate for macOS - удаление (обратимый по умолчанию).
#
# По умолчанию удаляется только КОД и автозапуск:
#   - LaunchAgent org.slate.panel (launchctl bootout/unload);
#   - LaunchAgent org.slate.tray, если ставился с --with-tray;
#   - monitor/*.py, monitor/web/, slate-run.sh, python.path, installer/,
#     llama-tray.py и tray-icon.png (код трея);
#   - ~/Library/LaunchAgents/org.slate.panel.plist и org.slate.tray.plist.
# СОХРАНЯЮТСЯ (runtime-state и данные):
#   - модели (models/), логи (logs/), скачанный рантайм (runtime/, bin/, tools/);
#   - настройки и состояние панели: monitor/slate.settings.json,
#     monitor/slate.state.json, monitor/model-settings.json,
#     monitor/provider.json, monitor/components-state.json, api.key;
#   - сгенерированные батники/ini профилей (monitor/*.bat, *.ini).
#
# Полное удаление: uninstall.command --remove-data (спросит подтверждение;
# без вопросов: --remove-data --yes).
set -eu

SLATE_HOME="${SLATE_HOME:-$HOME/Applications/Slate}"
LAUNCH_AGENT="$HOME/Library/LaunchAgents/org.slate.panel.plist"
LABEL="org.slate.panel"
TRAY_AGENT="$HOME/Library/LaunchAgents/org.slate.tray.plist"
TRAY_LABEL="org.slate.tray"
REMOVE_DATA=0
ASSUME_YES=0
for arg in "$@"; do
  case "$arg" in
    --remove-data) REMOVE_DATA=1 ;;
    -y|--yes) ASSUME_YES=1 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "Неизвестный аргумент: $arg" >&2; exit 2 ;;
  esac
done

say() { printf '[slate-uninstall] %s\n' "$*"; }
die() { printf '[slate-uninstall] ОШИБКА: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "uninstall.command рассчитан на macOS"
if [ "$(id -u)" -eq 0 ]; then
  die "не запускайте удаление от root/sudo: Slate живёт в вашем ~/Applications"
fi
[ -d "$SLATE_HOME" ] || { say "нет каталога $SLATE_HOME — уже удалено"; exit 0; }

if [ "$REMOVE_DATA" -eq 1 ] && [ "$ASSUME_YES" -ne 1 ]; then
  printf 'Удалить ВСЁ, включая модели/настройки/логи в %s? [y/N] ' "$SLATE_HOME"
  read -r answer || answer=""
  case "$answer" in
    y|Y|yes|YES) ;;
    *) die "отменено (без --remove-data код удаляется, данные сохраняются)" ;;
  esac
fi

# --- 1. автозапуск и процесс панели -----------------------------------------
say "останавливаю LaunchAgent $LABEL"
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl unload "$LAUNCH_AGENT" >/dev/null 2>&1 || true
rm -f "$LAUNCH_AGENT"
# опциональный трей (--with-tray): отдельный LaunchAgent org.slate.tray
say "останавливаю LaunchAgent $TRAY_LABEL (если ставился)"
launchctl bootout "gui/$(id -u)/$TRAY_LABEL" >/dev/null 2>&1 || true
launchctl unload "$TRAY_AGENT" >/dev/null 2>&1 || true
rm -f "$TRAY_AGENT"

# --- 2. полное удаление или только код --------------------------------------
if [ "$REMOVE_DATA" -eq 1 ]; then
  say "удаляю $SLATE_HOME целиком (--remove-data)"
  rm -rf "$SLATE_HOME"
  say "готово: Slate, рантайм, модели и логи удалены"
  exit 0
fi

say "удаляю код (runtime-state сохраняется)"
# monitor: код и web; state-файлы (*.json/*.bat/*.ini/*.log/*.out) остаются.
for pattern in "$SLATE_HOME"/monitor/*.py "$SLATE_HOME"/monitor/*.pyw; do
  [ -e "$pattern" ] && rm -f "$pattern"
done
rm -rf "$SLATE_HOME/monitor/web" "$SLATE_HOME/monitor/__pycache__"
rm -f "$SLATE_HOME/monitor/README.md"
# корень: лаунчер, python.path, скопированные пины, код трея (код установщика)
rm -f "$SLATE_HOME/slate-run.sh" "$SLATE_HOME/python.path"
rm -f "$SLATE_HOME/llama-tray.py" "$SLATE_HOME/tray-icon.png"
rm -rf "$SLATE_HOME/installer"

say "сохранено: models/, logs/, runtime/, bin/, tools/ и runtime-state панели"
say "  monitor/slate.settings.json, monitor/slate.state.json, monitor/provider.json,"
say "  monitor/model-settings.json, monitor/components-state.json, api.key"
say "полное удаление: uninstall.command --remove-data"
say "движок llama-server/Strata, если запущен, продолжает работать — остановите его"
say "в панели или завершите процесс вручную"
say "готово"