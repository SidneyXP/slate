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
и обновить, но не запускать панель сейчас). Опциональный menu-bar трей:
`./install.command --with-tray` (см. «Трей в menu bar» ниже).

## Gatekeeper: подпись и notarization не сделаны

DMG **не подписан и не нотаризован** (Apple Developer ID требует платного
аккаунта; signing/notarization — опциональный следующий этап, не входит в эту
сборку). Поэтому Gatekeeper может сказать «Slate нельзя открыть, разработчик не
подтверждён». Варианты:

- правый клик по `install.command` → «Открыть» → «Открыть» (один раз);
- или снять quarantine: `xattr -dr com.apple.quarantine /Applications/Slate`.

`install.command`, `uninstall.command` и `slate-run.sh` должны быть исполняемыми:
`chmod +x install.command uninstall.command`.

Это ограничение дистрибуции (DMG без Apple Developer ID), а не дефект Slate:
алерт «разработчик не подтверждён» после разрешения в Privacy & Security
ожидаем. Если macOS дополнительно помечает `install.command` карантином после
скачивания — снимите его: `xattr -dr com.apple.quarantine /Applications/Slate`.

## Если не скачивается рантайм (ошибка HTTPS/SSL)

`[fetch-runtime] ОШИБКА: ... <urlopen error unknown url type: https>` (или
`CERTIFICATE_VERIFY_FAILED`) означает проблему с Python-загрузчиком, а не с
сетью или URL: `install.command` берёт для шага 2 системный `python3`
(`command -v python3`), а у него не импортируется `ssl` (сборка без OpenSSL,
битая привязка библиотек у Homebrew/сторонней поставки) либо не установлены
корневые сертификаты (python.org без `Install Certificates.command`). Без
`ssl` urllib не регистрирует HTTPS-обработчик и отвечает `unknown url type:
https` ещё до сетевого запроса.

Что делает установщик: `scripts/fetch-runtime.py` при недоступном HTTPS в
urllib (и при ошибке TLS/сертификата) автоматически скачивает архив через
системный `curl` (`/usr/bin/curl`, системное хранилище сертификатов);
целостность всё равно проверяется по SHA256. Если `curl` тоже не сработал,
сообщение содержит подсказку. Проверить загрузчик:

```bash
python3 -c "import ssl; print(ssl.OPENSSL_VERSION)"
```

Варианты, если нужно починить сам `python3`: поставить Xcode Command Line
Tools (`xcode-select --install`) или Python с python.org и один раз выполнить
`/Applications/Python 3.x/Install Certificates.command`; либо временный обход
без переустановки — `SSL_CERT_FILE=/etc/ssl/cert.pem ./install.command`, либо
офлайн-архивы `SLATE_OFFLINE_DIR=/path/с/архивами ./install.command`.

## Архитектура: arm64 vs x64

- `arm64` (Apple Silicon) — `llama-prism-b12368-cefef7c-bin-macos-arm64.tar.gz`, Metal.
- `x64` (Intel) — `llama-prism-b12368-cefef7c-bin-macos-x64.tar.gz`; pin выбирается по
  `uname -m`, ставится только один вариант.

Сборка — форк PrismML (`PrismML-Eng/llama.cpp`): только он читает `PQ2_0`/`PTQ1_0`
(ggml type 142/143) — квантования моделей Ternary-Bonsai 2/2.5. Upstream llama.cpp
такие файлы отвергает; Metal-ядра этих типов тоже есть только в форке.

Ключи пинов — id движков из реестра (`monitor/slate_engines.py`): `prism`, `upstream`,
`strata` (+ `python`). Старый ключ `llama` читается как `prism` без перекачивания
(`LEGACY_COMPONENTS` в `scripts/fetch-runtime.py`).

Второй движок, `upstream` (`ggml-org/llama.cpp`, b13265), ставится в
`engines/upstream/` только на Apple Silicon: в релизе b13265 macOS-ассет есть
только `arm64`. На Intel Mac доступен один GGUF-движок — PrismML (`bin/`).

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
   распаковывает в каталоги реестра: `bin/` (prism), `engines/upstream/`
   (upstream llama.cpp, только Apple Silicon), `runtime/python/` (Python),
   `tools/strata/` (Strata, только Apple Silicon). Движок без сборки под
   архитектуру пропускается с пояснением. Повторный запуск с той же версией —
   skip; `--force` у fetch-runtime.py переустанавливает.
3. Пишет `python.path` и генерирует `slate-run.sh` (запуск `slate.py`, лог
   `logs/slate.out` с ротацией после 512 КБ). В pinned Python ставится
   `psutil` (best-effort через `pip`, с предупреждением при неудаче): без него
   CPU/RAM панели нулевые, а вердикты каталога «влезает ли квант» всегда
   «слишком велика». Вручную: `runtime/python/bin/python3 -m pip install psutil`
   и перезапуск панели.
4. Ставит `~/Library/LaunchAgents/org.slate.panel.plist` (`RunAtLoad=true`,
   `KeepAlive=false`) и загружает его. Логи launchd — `logs/launchd.out`/`.err`.
5. С `--with-tray` (после проверки зависимостей) — `org.slate.tray.plist`
   (`RunAtLoad=true`) и код трея: `llama-tray.py`, `tray-icon.png`.

Повторный запуск install.command — это обновление: код перезаписывается,
`bin/`, `tools/`, `runtime/`, `models/`, `logs/` и настройки сохраняются.

## Удаление

`uninstall.command` — убирает оба LaunchAgent (`org.slate.panel`,
`org.slate.tray`), код, `slate-run.sh`, `python.path`, `installer/`,
`llama-tray.py`, `tray-icon.png`; **сохраняет** runtime-state: `models/`,
`logs/`, `runtime/`, `bin/`, `tools/`, `api.key`, `monitor/*.json`,
`monitor/*.bat`, `monitor/*.ini`.

Полное удаление: `uninstall.command --remove-data` (спросит подтверждение,
`--yes` — без вопросов). Запущенный движок (llama-server/Strata) удаление кода
не останавливает — остановите его в панели.

## Трей в menu bar (14d, опционально)

Трей повторяет Windows-меню (открыть панель, старт/рестарт/стоп Slate, логи,
автозапуск), но управляет панелью через LaunchAgent `org.slate.panel`:
`launchctl bootstrap/bootout` (запасной путь `load -w`/`unload`), а если агент
не поднял порт — запускает `slate-run.sh` напрямую. Владелец порта
проверяется через psutil (cmdline `slate.py` / `llama-server` / `strata` под
каталогом установки): чужой процесс трей не подхватывает и не убивает.
Автозапуск трея — отдельный LaunchAgent `org.slate.tray`; тумблер в меню
правит `RunAtLoad` в его plist (VBS на macOS нет).

Зависимости ставятся в pinned Python Slate (не в системный `python3`):

```bash
~/Applications/Slate/runtime/python/bin/python3 -m pip install \
  pystray pyobjc-framework-Cocoa pyobjc-framework-Quartz Pillow psutil
```

`psutil` нужен для проверки владельца процесса: трей останавливает только свои
`slate.py`/`llama-server`/`strata` под каталогом установки.

Включение при установке:

```bash
./install.command --with-tray
```

`install.command` проверяет эти импорты, кладёт `llama-tray.py`, генерирует
`tray-icon.png` (`installer/mac/make-icon.py`, Pillow) и ставит
`~/Library/LaunchAgents/org.slate.tray.plist` с `RunAtLoad=true`. Повторный
`install.command` без `--with-tray` трей не удаляет: автозапуск выключается
тумблером в меню, полностью трей убирает `uninstall.command` (он удаляет оба
LaunchAgent и код трея). Запуск вручную:

```bash
~/Applications/Slate/runtime/python/bin/python3 \
  ~/Applications/Slate/llama-tray.py --no-autostart-stack
```

CLI-режимы (`--start-stack`, `--stop-stack`, `--restart-slate` и т.п.)
работают headless, без pystray/pyobjc.

Ограничения:

- иконка монохромная template (цветные состояния Windows-иконки не
  переносятся); без Pillow/pyobjc иконки нет — трей не стартует, причина
  пишется в `logs/tray.log`, CLI-режимы продолжают работать;
- pystray на macOS требует pyobjc-framework-Cocoa/Quartz — это те же
  зависимости, что и у menu bar; без них только CLI;
- без psutil трей не определяет владельца порта и ничего не останавливает
  (fail-safe: чужие процессы не трогаются);
- остановка движка best-effort: SIGTERM только своим `llama-server`/`strata`
  (проверка владения до сигнала), чужие процессы не трогаются;
- трей не запускает движок напрямую — модель грузится из панели;
- Gatekeeper/quarantine для трея тот же, что для `install.command`.

## Диагностика

- Установка: вывод `install.command` (префикс `[slate-install]`,
  `[fetch-runtime]`).
- Панель: `~/Applications/Slate/logs/slate.out`, `logs/launchd.err`.
- LaunchAgent: `launchctl print gui/$(id -u)/org.slate.panel`,
  `plutil -lint ~/Library/LaunchAgents/org.slate.panel.plist`.