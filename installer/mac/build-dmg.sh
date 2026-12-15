#!/bin/bash
# build-dmg.sh - сборка Slate-mac-<arch>.dmg из payload (macOS, CI macos-14).
#
# Раскладка DMG-папки Slate:
#   install.command, uninstall.command, README.md, LICENSE, NOTICE
#   monitor/                 payload (тот же код, что Windows-установщик)
#   llama-tray.py            опциональный menu-bar трей (install --with-tray)
#   scripts/fetch-runtime.py pinned-загрузчик рантайма
#   installer/pins-mac.json  mac-пины (SHA256)
#   installer/make-icon.py   генератор tray-icon.png (Pillow)
#   installer/mac/org.slate.panel.plist.tpl  шаблон LaunchAgent (install.command шаг 5)
#
# Подпись и notarization НЕ выполняются: это опциональный следующий этап
# (нужен Apple Developer ID). Gatekeeper-предупреждение описано в README.md.
set -eu

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/installer/dist"
while [ "$#" -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "Неизвестный аргумент: $1" >&2; exit 2 ;;
  esac
done

say() { printf '[build-dmg] %s\n' "$*"; }
die() { printf '[build-dmg] ОШИБКА: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "DMG собирается только на macOS (hdiutil)"
command -v hdiutil >/dev/null 2>&1 || die "нет hdiutil"
[ -d "$REPO/installer/payload/monitor" ] || die "нет installer/payload/monitor"
[ -f "$REPO/installer/mac/install.command" ] || die "нет installer/mac/install.command"
[ -f "$REPO/scripts/fetch-runtime.py" ] || die "нет scripts/fetch-runtime.py"
[ -f "$REPO/installer/pins-mac.json" ] || die "нет installer/pins-mac.json"

ARCH="$(uname -m)"
case "$ARCH" in
  arm64) DMG_ARCH="arm64" ;;
  x86_64) DMG_ARCH="x64" ;;
  *) DMG_ARCH="$ARCH" ;;
esac

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/slate-dmg.XXXXXX")"
cleanup() { rm -rf "$STAGE"; }
trap cleanup EXIT
APP="$STAGE/Slate"
mkdir -p "$APP/installer/mac" "$APP/scripts"

# payload -> monitor/ (источник — git-checkout, не живой C:\llama)
rsync -a "$REPO/installer/payload/monitor/" "$APP/monitor/"
cp "$REPO/installer/mac/install.command" "$APP/install.command"
cp "$REPO/installer/mac/uninstall.command" "$APP/uninstall.command"
cp "$REPO/installer/mac/README.md" "$APP/README.md"
cp "$REPO/scripts/fetch-runtime.py" "$APP/scripts/fetch-runtime.py"
cp "$REPO/installer/pins-mac.json" "$APP/installer/pins-mac.json"
cp "$REPO/installer/mac/org.slate.panel.plist.tpl" "$APP/installer/mac/org.slate.panel.plist.tpl"
cp "$REPO/installer/mac/make-icon.py" "$APP/installer/make-icon.py"
cp "$REPO/installer/payload/llama-tray.py" "$APP/llama-tray.py"
for extra in LICENSE NOTICE; do
  [ -f "$REPO/$extra" ] && cp "$REPO/$extra" "$APP/$extra"
done
chmod +x "$APP/install.command" "$APP/uninstall.command"

# sanity: без этих файлов установка на mac не поднимется
for rel in monitor/slate.py monitor/slate_platform.py monitor/web/index.html \
           scripts/fetch-runtime.py installer/pins-mac.json README.md \
           installer/mac/org.slate.panel.plist.tpl \
           llama-tray.py installer/make-icon.py; do
  [ -e "$APP/$rel" ] || die "в DMG нет $rel"
done
# runtime-state не должен утечь в DMG из рабочего дерева
for rel in monitor/provider.json monitor/slate.settings.json monitor/slate.state.json \
           monitor/components-state.json; do
  [ ! -e "$APP/$rel" ] || die "в DMG попал runtime-state: $rel"
done

mkdir -p "$OUT"
DMG="$OUT/Slate-mac-$DMG_ARCH.dmg"
say "hdiutil: $DMG"
hdiutil create -volname "Slate" -srcfolder "$APP" -ov -format UDZO "$DMG" >/dev/null
shasum -a 256 "$DMG" | tee "$DMG.sha256"
say "готово: $DMG"

# Опционально (не реализовано в этой сборке): подпись и notarization требуют
# Apple Developer ID и отдельных секретов CI:
#   codesign --deep --force --options runtime --sign "Developer ID Application: ..." "$APP/install.command"
#   xcrun notarytool submit "$DMG" --apple-id ... --team-id ... --password ... --wait
#   xcrun stapler staple "$DMG"