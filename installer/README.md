# Slate — установочный пакет

Скрытый запуск стека локального инференса (llama-server + Slate) с иконкой
в трее вместо окон cmd/Windows Terminal.

## Что это

- `llama-tray.py` — трей на pythonw + pystray. Дети стартуют с
  `CREATE_NO_WINDOW`, поэтому окон нет вообще; трей переживает закрытие
  любого терминала и не даёт запустить вторую копию (mutex).
- Иконка в трее у часов: рамка зелёная — оба сервиса работают, жёлтая —
  один, серая — оба остановлены. Двойной клик открывает Slate
  (http://127.0.0.1:8090/). Правый клик: запуск/перезапуск/остановка стека,
  перезапуск Slate, логи, автозапуск при входе в Windows, выход из трея
  (серверы при этом продолжают работать).

## Состав пакета

| Файл | Что |
|---|---|
| `Slate-Setup.zip` | zip-пакет (распаковать и запустить `install.bat`); собирается `build-package.ps1` |
| `install.bat` / `install.ps1` | CLI-установщик zip-пакета (двойной клик по .bat) |
| `uninstall.bat` / `uninstall.ps1` | удаление пакета |
| `payload\` | то, что ставит мастер: `llama-tray.py/.vbs/.ico`, `stack-up.ps1`, `slate-restart.ps1`, шаблоны `start-engine.bat.tpl`/`slate-run.bat.tpl`, `uninstall.ps1`, `fetch-runtime.ps1` и всё дерево `monitor\` (код и `web\`, без пользовательского состояния) |
| `pins.json` | версии и SHA256 рантайма (llama.cpp, Python, Strata) для `fetch-runtime.ps1` |
| `make-icon.py` | генератор `llama-tray.ico` (Pillow) |
| `build-package.ps1` | пересборка zip-пакета из живой установки (`-InstallDir`, по умолчанию `C:\llama`) |
| `build-installer.ps1` | сборка мастера `dist\Slate-Setup.exe` из checkout (см. «Сборка мастера») |
| `stage\` | вывод `build-package.ps1` (untracked, `/installer/stage/` в `.gitignore`); пересоздаётся с нуля, руками не править |
| `dist\` | вывод `build-installer.ps1` (gitignored), руками не править |

## Установка из zip (`install.bat`)

Zip-путь ставит оболочку поверх готовой локальной сборки: нужна уже установленная
llama.cpp в `C:\llama` (`bin\llama-server.exe`; модели пакет не трогает и не
переустанавливает). Мастер `Setup.exe`, наоборот, скачивает llama.cpp и embedded
Python сам (см. «Мастер установки»).

Требования: Python 3.12+ 64-бит (порядок поиска: `-PythonExe`, затем `py -3`,
затем user-installs Python312/313, затем `python.exe` из PATH; заглушка
`…\WindowsApps\python*.exe` отбрасывается, версия и разрядность проверяются).
Найденный `pythonw.exe` записывается в `C:\llama\python.path` — из него его
берут ярлыки, автозапуск, `stack-up.ps1` и `slate-restart.ps1`.

SFX-`.exe` намеренно не поставляется: IExpress-самораспаковщик Касперский
завершает как `PDM:Trojan.Win32.Generic` (ложное срабатывание на извлечение
CAB, событие «Процесс завершен» по `Slate-Setup.exe`). Прозрачный путь —
zip + `install.bat`, все скрипты открыты для проверки.

Запусти `install.bat`. Установщик:

1. находит Python и ставит зависимости: `pip install --user pystray pillow
   psutil pynvml nvidia-ml-py` (если чего-то нет);
2. проверяет порты `-SlatePort` (8090) и `-EnginePort` (8082). Занятый чужим
   процессом порт не отбирается: установщик показывает владельца (pid, имя,
   путь) и берёт свободный из 8080–8099 (`-AutoPort`) или спрашивает. Свои
   процессы (`llama-server` из `C:\llama\bin`, python со `slate.py` или
   `llama-tray.py` из `C:\llama`) конфликтом не считаются;
3. создаёт `C:\llama\api.key`, если его нет (64 символа, только чтение для
   пользователя). Существующий ключ не перезаписывается — для замены
   `-RotateApiKey`;
4. копирует файлы пакета в `C:\llama` (отличающиеся файлы сначала бэкапятся
   суффиксом `.<дата-время>`) и прописывает в скопированные файлы выбранные
   порты: `llama-tray.py`, `monitor\slate-restart.ps1`, `stack-up.ps1`,
   `monitor\slate-run.bat` (а также `monitor\slate.py` и
   `monitor\smoke_pages.py`, если они уже лежат в `C:\llama`);
5. создаёт ярлык **«Slate»** на Рабочем столе и в меню Пуск
   (иконка — `llama-tray.ico`, та же буква L, что и в трее);
6. запускает трей скрыто (WMI → pythonw): стек поднимается без окон,
   у часов появится иконка. Первый раз Windows может спрятать её под `^` —
   перетащи её на таскбар, чтобы закрепилась видимой.

7. **Зависимости Python** ставятся автоматически выбранным интерпретатором:
   `install.ps1` (шаг «Зависимости») и `install-core.ps1` мастера выполняют
   `pip install --user pystray Pillow psutil nvidia-ml-py`, если чего-то нет.
   Офлайн-установка мастера: колёса (`.whl`) в `-OfflineDir\wheels` (или самом
   `-OfflineDir`) — pip пойдёт с `--no-index --find-links`; без колёс — по сети.
   При недоступности сети установщик выдаёт предупреждение с ручной командой.
   llama-server.exe и embedded Python мастер скачивает сам (`fetch-runtime.ps1`,
   пины с SHA256 в `pins.json`); CPU-сборка — задача «Использовать CPU-сборку»
   (без видеокарты NVIDIA включается принудительно).

Параметры `install.ps1`:

| Параметр | Смысл |
|---|---|
| `-InstallDir C:\llama` | куда ставить (по умолчанию `C:\llama`) |
| `-PythonExe PATH` | конкретный `python.exe`; иначе автопоиск |
| `-SlatePort 8090` / `-EnginePort 8082` | порты панели и движка |
| `-AutoPort` | при конфликте молча взять свободный из 8080–8099 |
| `-WhatIf` | показать план (Python, порты, файлы) и выйти, ничего не меняя |
| `-NoLaunch` / `-NoShortcuts` / `-WithAutostart` | без запуска / без ярлыков / автозапуск |
| `-Mode balanced\|speed\|quality` | режим подбора модели |
| `-SkipModelSetup` / `-Benchmark` / `-ApplyModel` | шаг подбора: пропустить / замерить / записать результат |
| `-FixBat` | разрешить правку `start-engine.bat`: `--port` и `--cors-origins` (бэкап) |
| `-RotateApiKey` | перегенерировать `api.key` |
| `-NoPrompt` | без вопросов в консоли (для запуска из скрипта/CI) |

`start-engine.bat` без `-FixBat` не переписывается: если `--port` в нём не
совпадает с выбранным, установщик только предупреждает.

Шаг подбора модели требует папку `C:\llama\monitor` с `slate_setup.py`. Zip-пакет
сам эту папку не ставит: на чистой машине шаг честно пропускается с
предупреждением (мастер `Setup.exe` ставит `monitor\` из payload).

## После установки

- Ярлык «Slate» / меню трея — запуск стека. Уже поднятый стек
  подхватывается без перезапуска; перезапуск целиком — пункт меню
  «Перезапустить стек (скрыто)».
- Прямой двойной клик по `C:\llama\start-engine.bat` по-прежнему открывает
  консоль — это «передний» отладочный запуск, для фона используйте трей.
- Логи: `C:\llama\logs\server.log`, `C:\llama\logs\tray.log`,
  `C:\llama\monitor\slate.out`.

## Удаление

`uninstall.ps1` (или оставить только ярлыки — удали их руками): удаляет
ярлыки и автозапуск, останавливает трей. Сам llama-server/Slate по умолчанию
не трогает. Опции: `-StopStack` (остановить и серверы; порты — `-SlatePort`,
`-EnginePort`), `-RemoveFiles` (удалить `llama-tray.py/.vbs/.ico` из
`C:\llama`; `stack-up.ps1` и `slate-restart.ps1` остаются — старые версии
лежат рядом бэкапами).

## Пересборка zip-пакета

`build-package.ps1` собирает zip-пакет из живой установки (`-InstallDir`, по
умолчанию `C:\llama`): синхронизирует `payload\` с живыми файлами, перерисовывает
`.ico` и заново создаёт `stage\` и `Slate-Setup.zip`. `stage\` — только вывод
сборки (untracked, в `.gitignore`): его не правят руками и не коммитят.
Опциональный legacy `Slate-Setup.exe` (IExpress) — только с явным флагом
`-WithSfx`; учитывай ложные детекты антивирусов на самораспаковку.

## Мастер установки (Setup.exe)

`dist\Slate-Setup.exe` — обычный установщик Windows на Inno Setup 6:
приветствие → папка → задачи (значок на Рабочем столе, автозапуск, запуск после
установки, CPU-сборка, Strata) → порты Slate и движка с проверкой занятости
(мастер предлагает свободный, чужой процесс не трогает; свои процессы установки
конфликтом не считаются) → готово → прогресс → финиш. Ставится в `C:\llama`
(папку можно изменить), регистрируется в «Приложения и возможности»,
Деинсталлятор — `unins000.exe`. Ярлыки ведут на `wscript.exe llama-tray.vbs`,
поэтому путь к Python в них не зашит.

Внутри мастера работает `install-core.ps1`: скачивает рантайм (`fetch-runtime.ps1`:
llama.cpp и embedded Python, пины с SHA256 в `pins.json`), находит Python
(3.12+, x64; сначала `runtime\python`), ставит зависимости, создаёт `api.key`,
копирует файлы с бэкапами, прописывает выбранные порты в трей и скрипты запуска,
по флажку пишет автозапуск и сохраняет итог в `logs\install-result.json` (мастер
показывает ошибку, если что-то не так).

На странице задач мастер один раз показывает предупреждения о требованиях (не
блокируют установку и молчат в тихом режиме):

- **NVIDIA**: детект через `Win32_VideoController`; если карты NVIDIA нет, мастер
  принудительно ставит CPU-сборку, даже когда задача «CPU» не отмечена.
- **VC++ 2015-2022 x64 Redistributable**: проверка ключа
  `HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64` (нативный и
  WOW6432Node); без него — ссылка на `vc_redist.x64.exe`.
- **tar.exe**: `%SystemRoot%\System32\tar.exe` или PATH. `fetch-runtime.ps1`
  проверяет tar до скачивания и в ошибке предлагает альтернативы (OfflineDir/zip/
  системный Python), а не падает после гигабайтов загрузки.

`fetch-runtime.ps1` хранится в UTF-8 с BOM (PS 5.1 иначе читает русский текст как
ANSI) и включает TLS 1.2 до первой загрузки.

Порты: мастер ищет свободный порт сам (`FindFreePort`), `install-core.ps1`
перепроверяет его (`Test-PortFree`) и применяет к файлам через `Set-FilePorts`
(маркеры `SLATE_PORT`/`LLAMA_PORT`): `llama-tray.py`, `stack-up.ps1`,
`slate-restart.ps1`, `monitor\slate-restart.ps1`; `monitor\slate.py` получает порты
через CLI из сгенерированного `monitor\slate-run.bat`.

Strata — опциональная задача мастера. Публикуемый Windows-zip — самодостаточный
терминальный бандл: `bin\strata.cmd` со своим Python. После распаковки
`install-core.ps1` проверяет точку входа через `Find-StrataEntry` (сначала `bin\`,
затем корень; `.cmd` предпочтительнее `.exe`, расширение не обязательно) и падает
с перечнем искомого, если точки входа нет.

### Сборка мастера

`build-installer.ps1` синхронизирует `payload\` из `-SourceDir` (по умолчанию —
этот checkout/worktree, `..\` от `installer\`), а не из живой установки. Явный
`-SourceDir` на живой каталог — осознанный выбор, а не дефолт.

Из `payload\monitor\` не копируются runtime state, результаты, логи, бэкапы и
мусор ОС: `Test-ExcludedName` отбрасывает `slate.out`, `api.key`,
`slate.settings.json`, `model-settings.json`, `provider.json`,
`models-preset.ini`, `slate.state.json`, `router-engine.bat`,
`components-state.json`, `update-backup.json`, `.update-argv.json`, `Thumbs.db`,
`.DS_Store`, `fit-*`, `setup-bench-*`, `*.jsonl`, `*.out`, `*.log`, `*.tmp`,
`*.err`, `*.dir` и каталоги `__pycache__`, `logs`, `shots`. `$devOnly` — явный
список dev-скриптов дерева разработки: новый dev-скрипт в `monitor\` уедет в
релиз, если не дописать его туда. Дрейф ловит `tests/test_payload_sync.py`: он
сравнивает committed-блобы HEAD (`monitor\` ↔ `payload\monitor\`), а не рабочие
файлы.

`llama-tray.vbs` в checkout не хранится (gitignored) — берётся из committed
payload; `fetch-runtime.ps1` живёт только в payload. `pins.json` в payload не
копируется: `.iss` берёт его из папки установщика.

ISCC: если Inno Setup 6 не найден, скрипт печатает `ISCC absent`, выполняет
структурные проверки (все `Source:` из `[Files]` на месте) и завершается успешно;
компилятор человек ставит отдельно (`winget install JRSoftware.InnoSetup`). Если
ISCC найден, сборка обязана напечатать `Successful compile`, иначе скрипт падает.
Результат — `dist\Slate-Setup.exe`; `dist\` в `.gitignore`: это build-output, перед
релизом его пересобирают на финальном HEAD. `-CheckOnly`/`-SkipCompile` — только
синхронизация и структурные проверки.

Тихая установка: `Slate-Setup.exe /VERYSILENT /SLATEPORT=8090 /ENGINEPORT=8082 /TASKS="desktopicon,autostart"`.

## История и публикация

Историю перед публикацией чистит `scripts/purge-history.ps1`, runbook —
`docs/HISTORY-PURGE.md`. По умолчанию скрипт только печатает план (prepare-only);
`-Execute` переписывает временный mirror и проверяет его, force-push — только
`-Execute -Push -Yes` после отдельного подтверждения. Живой checkout скрипт не
трогает.

CLI-путь (`install.bat` + zip) остаётся для тех, кому нужен скрипт без окна.
