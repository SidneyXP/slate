# Slate для macOS (DMG + install.command)

Установка Slate на macOS без root: код панели в `~/Applications/Slate`,
pinned-рантайм (llama.cpp Metal, Python, Strata control) со сверкой SHA256,
автозапуск панели через LaunchAgent `org.slate.panel`.

## Что внутри DMG

```
Slate/
  install.command            установка/обновление (двойной клик)
  uninstall.command          удаление (по умолчанию код, данные сохраняются)
  README.md                  этот файл
  LICENSE, NOTICE            лицензии Slate и сторонних компонентов
  monitor/                   код панели и web/ (payload, без runtime-state)
  scripts/fetch-runtime.py   загрузка рантайма по пинам, SHA256, tar.gz
  installer/pins-mac.json    единственный источник mac-пинов (версии + SHA256)
```

Windows-пины (`installer/pins.json`) и Windows-установщик (`installer/*.ps1`)
не затрагиваются: у mac свой файл пинов, чтобы Windows-сборка не качала
mac-архивы.

## Требования

- macOS 12+ (arm64 — Apple Silicon, Metal; x64 — Intel).
- `python3` для самого установщика (на macOS это Xcode Command Line Tools:
  `xcode-select --install`). Рантайм Slate — отдельный pinned Python от astral,
  качается установщиком.
- Интернет (или `SLATE_OFFLINE_DIR=/path/с/архивами` — тогда архивы берутся с
  диска и всё равно сверяются по SHA256).

## Установка

1. Открыть DMG, перетащить папку `Slate` в `Applications` (или куда удобно).
2. Двойной клик `install.command`. Если macOS ругается «нет прав на запуск» —
   см. Gatekeeper ниже.
3. Панель: <http://127.0.0.1:8090/> (движок по умолчанию — 8082).

Из терминала: `./install.command` (или `./install.command --no-load` — поставить
и обновить, но не запускать панель сейчас).

## Gatekeeper: подпись и notarization не сделаны

DMG **не подписан и не нотаризован** (Apple Developer ID требует платного
аккаунта; signing/notarization — опциональный следующий этап, не входит в эту
сборку). Поэтому Gatekeeper может сказать «Slate нельзя открыть, разработчик не
подтверждён». Варианты:

- правый клик по `install.command` → «Открыть» → «Открыть» (один раз);
- или снять quarantine: `xattr -dr com.apple.quarantine /Applications/Slate`.

`install.command`, `uninstall.command` и `slate-run.sh` должны быть исполняемыми:
`chmod +x install.command uninstall.command`.

## Архитектура: arm64 vs x64

- `arm64` (Apple Silicon) — `llama-b13146-bin-macos-arm64.tar.gz`, Metal.
- `x64` (Intel) — `llama-b13146-bin-macos-x64.tar.gz`; pin выбирается по
  `uname -m`, ставится только один вариант.

Strata control для mac существует **только под arm64** (в релизе v0.2.30 нет
`macos-x86_64`-ассета). На Intel Mac панель и llama.cpp работают, а Strata-
провайдер недоступен — это ограничение вендора, не установщика.

## Strata: ревизия для mac отстаёт

В релизе Strata v0.2.30 лежит `strata-control-0.1.77-macos-arm64.tar.gz`, тогда
как Windows-ассет — `0.1.79` (mac-ревизия отстаёт на 2). Пин фиксирует реальные
байты релиза (SHA256 сверен с `SHA256SUMS.txt`): обновлять вместе с Windows-
пином, когда вендор выпустит mac 0.1.79+.

Движок Metal Strata **установщик не качает**: Strata сама тянет его из своего
signed feed (`strata-feed.json` + `.sig`, подписанный feed) при первом запуске.
Поэтому `strata-control-*.tar.gz` в DMG — только точка входа CLI.

## Что делает install.command

1. Копирует `monitor/` в `~/Applications/Slate/monitor` (rsync, runtime-state
   исключён — настройки/состояние/логи остаются).
2. `scripts/fetch-runtime.py`: скачивает pinned-архивы, сверяет SHA256,
   распаковывает в `bin/` (llama.cpp), `runtime/python/` (Python), `tools/strata/`
   (Strata). Повторный запуск с той же версией — skip; `--force` у
   fetch-runtime.py переустанавливает.
3. Пишет `python.path` и генерирует `slate-run.sh` (запуск `slate.py`, лог
   `logs/slate.out` с ротацией после 512 КБ).
4. Ставит `~/Library/LaunchAgents/org.slate.panel.plist` (`RunAtLoad=true`,
   `KeepAlive=false`) и загружает его. Логи launchd — `logs/launchd.out`/`.err`.

Повторный запуск install.command — это обновление: код перезаписывается,
`bin/`, `tools/`, `runtime/`, `models/`, `logs/` и настройки сохраняются.

## Удаление

`uninstall.command` — убирает LaunchAgent, код, `slate-run.sh`, `python.path`,
`installer/`; **сохраняет** runtime-state: `models/`, `logs/`, `runtime/`,
`bin/`, `tools/`, `api.key`, `monitor/*.json`, `monitor/*.bat`, `monitor/*.ini`.

Полное удаление: `uninstall.command --remove-data` (спросит подтверждение,
`--yes` — без вопросов). Запущенный движок (llama-server/Strata) удаление кода
не останавливает — остановите его в панели.

## Трей на macOS — опционально, позже

Текущая mac-сборка — LaunchAgent + веб-панель, без иконки в menu bar.
mac-трей (pystray + pyobjc, меню старт/стоп Slate и статус портов) — отдельный
опциональный этап (14d в плане), в эту поставку не входит.

## Диагностика

- Установка: вывод `install.command` (префикс `[slate-install]`,
  `[fetch-runtime]`).
- Панель: `~/Applications/Slate/logs/slate.out`, `logs/launchd.err`.
- LaunchAgent: `launchctl print gui/$(id -u)/org.slate.panel`,
  `plutil -lint ~/Library/LaunchAgents/org.slate.panel.plist`.