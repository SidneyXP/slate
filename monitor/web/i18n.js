"use strict";
/* i18n.js - переключатель RU/EN рядом с кнопкой темы (slate.lang в localStorage).
   Дефолт EN. Перевод - runtime по DOM (MutationObserver), апстрим app.js не трогаем:
   оригинальный RU хранится для каждого узла, при переключении восстанавливается/переводится. */
(function () {
  var EXACT = {
    "Strata — не llama.cpp": "Strata — not llama.cpp",
    "не llama.cpp": "not llama.cpp",
    "вспомогательный — не модель": "auxiliary — not a model",
    "компаньон": "companion",
    "Запускается движком llama.cpp": "Runs on llama.cpp",
    "Запускается движком Strata": "Runs on Strata",
    "Вспомогательный файл или репозиторий без самостоятельной модели": "Auxiliary file or repository without a standalone model",
    "Файл занят процессом — остановите движок": "File is busy — stop the engine",
    "Панель": "Home", "Главная": "Home",
    "Slate · Панель": "Slate · Home", "Slate · Главная": "Slate · Home",
    "Slate · Модели": "Slate · Models", "Slate · Настройки движка": "Slate · Engine settings",
    "Slate · Запросы": "Slate · Requests", "Slate · Установка": "Slate · Setup",
    "Разделы Slate": "Slate sections",
    "Запросы": "Requests", "Модели": "Models", "Установка": "Setup", "Настройки": "Settings",
    "Настройки движка": "Engine settings",
    "Палитра": "Palette", "Палитра: терракота (12.9:1). Клик - яркий оранжевый, P": "Palette: terracotta (12.9:1). Click - bright orange, P",
    "Палитра: яркий оранжевый (16:1). Клик - лёд, P": "Palette: bright orange (16:1). Click - ice, P",
    "Выгрузить": "Unload", "Загрузить": "Load", "Загрузить модель": "Load model", "Остановить": "Stop",
    "Загрузить модель, выбранную в списке под кнопкой: текущая сначала выгружается, затем грузится выбранная": "Load the model picked below: the current one unloads first, then the picked one loads",
    "Выгрузить модель: llama.cpp не умеет выгружать её из живого процесса, поэтому движок будет остановлен": "Unload model: llama.cpp cannot unload it from a live process, so the engine will be stopped",
    "Остановить движок: VRAM и RAM освободятся": "Stop engine: VRAM and RAM will be freed",
    "Запустить пустой роутер без модели (пресет из локальных моделей)": "Start an empty router without a model (preset from local models)",
    "Модель не загружена": "No model loaded", "Модель загружается": "Model loading", "Загружается": "Loading",
    "Сервер недоступен": "Server unavailable", "Движок не отвечает": "Engine not responding",
    "Офлайн": "Offline", "Онлайн": "Online", "Подключено к движку": "Connected to engine",
    "Slate не подключён к движку": "Slate is not connected to the engine",
    "Выбери запрос, чтобы прочитать его промпт, рассуждение и ответ. j и k листают список.": "Pick a request to read its prompt, reasoning and answer. j and k move through the list.",
    "Запросы Slate": "Slate requests", "Запросы через Slate": "Requests via Slate",
    "Ключ API": "API key", "Ключ API (необязательно)": "API key (optional)",
    "Этому серверу нужен ключ API": "This server needs an API key",
    "Нет ключа": "No key", "Ключ не задан": "No key set",
    "К последним": "To latest", "Каталог локальных моделей": "Local model catalog",
    "Локальные модели": "Local models", "Загрузки": "Downloads", "Скачать с Hugging Face": "Download from Hugging Face",
    "Поиск по репозиторию или имени файла": "Search by repo or file name",
    "Сначала исправьте": "Fix first", "Нет совпадений": "No matches",
    "Моделей пока нет": "No models yet", "Модель не найдена": "Model not found",
    "Загружаем файлы и размеры…": "Loading files and sizes…",
    "Файлы и размеры": "Files and sizes", "страница на Hugging Face": "page on Hugging Face",
    "репозиторий": "repository", "репозитория": "repository",
    "нет данных": "no data", "ошибка": "error", "готово": "done", "отменено": "cancelled",
    "В очереди": "Queued", "в очереди": "queued", "скачивается": "downloading",
    "Параметров нет.": "No parameters.", "Ничего не нашлось.": "Nothing found.", "По запросу ничего не найдено.": "Nothing found for this query.",
    "Моделей не найдено — скачайте в мастере «Установка» (шаг 2 «Модель») или положите GGUF в папку моделей.": "No models found — download in the Setup wizard (step 2 “Model”) or put a GGUF in the models folder.",
    "Локально установленные GGUF. Скачивание — в мастере «Установка», шаг 2 «Модель». «В настройки» подставит путь в раздел «Настройки движка» — применение потребует рестарта движка.": "Locally installed GGUF files. Downloading is in the Setup wizard, step 2 “Model”. “To settings” inserts the path into the “Engine settings” section — applying will require an engine restart.",
    "Каталог недоступен": "Catalog unavailable", "Каталог недоступен:": "Catalog unavailable:",
    "Не удалось просканировать модели": "Could not scan models", "Не удалось получить детали": "Could not get details",
    "Подробнее": "Details", "Свернуть": "Collapse", "Развернуть": "Expand", "Показать": "Show",
    "Загружаем схему параметров…": "Loading parameter schema…",
    "Не удалось загрузить настройки": "Could not load settings", "Не удалось измерить машину": "Could not measure this machine",
    "Не удалось просканировать модели:": "Could not scan models:", "Подбор не удался": "Fit failed",
    "Измеряем…": "Measuring…", "Сканируем папку моделей…": "Scanning the models folder…",
    "Ищем на Hugging Face…": "Searching Hugging Face…", "Спрашиваем Hugging Face…": "Asking Hugging Face…",
    "Считаем подбор под вашу машину и модель…": "Sizing for your machine and model…",
    "Загруженных основных моделей нет (draft и вспомогательные файлы скрыты). Скачайте модель во вкладке Hugging Face.": "No local main models (draft and auxiliary files are hidden). Download a model in the Hugging Face tab.",
    "Локальных GGUF нет. Скачайте модель во вкладке Hugging Face или положите файл в папку моделей.": "No local GGUF files. Download a model in the Hugging Face tab or put a file in the models folder.",
    "Под фильтр ничего не подошло — включите «не влезает» или измените запрос.": "Nothing matches the filter — enable “doesn't fit” or change the query.",
    "Моделей не найдено.": "No models found.", "Модель:": "Model:", "Режим:": "Mode:",
    "Скорость": "Speed", "Качество": "Quality", "Сбалансированный": "Balanced", "Ручной": "Manual",
    "Максимальное качество": "Maximum quality", "Максимальная скорость": "Maximum speed",
    "Режим подобран по ТТХ": "Mode picked from specs",
    "Дефолт для агентной работы: контекст до 32k, KV q8_0, запас ~12% VRAM. Скорость и качество без крайностей.": "Default for agentic work: context up to 32k, KV q8_0, ~12% VRAM headroom. Speed and quality without extremes.",
    "Режим задаёт бюджет VRAM, лимит контекста, тип KV-кэша и запас под CUDA-графы. Точные флаги посчитает шаг 4 по выбранной модели.": "The mode sets the VRAM budget, context limit, KV cache type and CUDA-graph headroom. Step 4 computes exact flags for the chosen model.",
    "Замеры Slate: NVML (GPU/VRAM/драйвер), psutil (CPU/RAM), свободное место на диске моделей и состояние текущего движка.": "Slate measurements: NVML (GPU/VRAM/driver), psutil (CPU/RAM), free space on the models disk and current engine state.",
    "Движок будет остановлен и поднят с новыми флагами. На время загрузки запросы через Slate получат 502, активные генерации прервутся. Сам Slate не перезапускается.": "The engine will be stopped and restarted with new flags. While it loads, requests via Slate get 502 and active generations break. Slate itself is not restarted.",
    "Пресеты-дельты (накладываются поверх текущего, не пересчитывают под железо):": "Delta presets (applied on top of the current config, not resized for hardware):",
    "Применить к start-engine.bat?": "Apply to start-engine.bat?", "Применить к start-engine.bat…": "Applying to start-engine.bat…",
    "Записать файл": "Write file", "Скачать start-engine.bat": "Download start-engine.bat",
    "Сохранить черновик (Slate)": "Save draft (Slate)", "Загрузить черновик": "Load draft",
    "Команда запуска": "Launch command", "Изменений нет.": "No changes.",
    "Изменений относительно start-engine.bat нет — записывать нечего.": "No changes vs start-engine.bat — nothing to write.",
    "Команда скопирована.": "Command copied.", "Команда валидна.": "Command is valid.",
    "К базовому": "To base", "Вернуть параметры группы к базовому конфигу": "Reset group parameters to the base config",
    "Базовый конфиг": "Base config", "Расширенные параметры": "Advanced parameters",
    "Работающий процесс": "Running process", "Сохранить настройки?": "Save settings?",
    "Сохранить настройки для модели?": "Save settings for this model?",
    "Сохранить для модели": "Save for model", "Удалить настройки модели": "Delete model settings",
    "Сбросить настройки модели": "Reset model settings",
    "Текущая модель сервера": "Server's current model", "контекст сервера: ": "server context: ",
    "Сортировка": "Sort", "по возрастанию": "ascending", "по убыванию": "descending",
    "Тренды (новые за 30 дней)": "Trending (new in 30 days)", "тренды (новые за 30 дней)": "trending (new in 30 days)",
    "Скачать и настроить": "Download and configure", "Скачивание": "Downloading",
    "Запускаем скачивание…": "Starting download…", "Скачать": "Download",
    "Отмена": "Cancel", "Отменить": "Cancel", "Удалить": "Delete", "Копировать": "Copy",
    "Выгрузить модель?": "Unload model?", "Загрузить выбранную модель?": "Load the selected model?",
    "Перезапустить движок?": "Restart engine?", "Остановить движок?": "Stop engine?",
    "Запустить роутер?": "Start router?", "Запустить пустой роутер?": "Start empty router?",
    "флаги сервера ЛЛМ": "LLM server flags",
    "Флаги сервера ЛЛМ": "LLM server flags",
    "— нет загруженных моделей —": "— no loaded models —",
    "1 слот": "1 slot", "1 слот · занят": "1 slot · busy", "1 слот · простой": "1 slot · idle",
    "1 активен": "1 active", "активен": "active", "активна": "active",
    "Простой": "Idle", "простой": "idle", "Спит": "Sleeping", "спит": "sleeping",
    "Всё в VRAM": "All in VRAM", "Используется RAM": "Uses RAM", "Используется SSD": "Uses SSD",
    "Из RAM": "From RAM", "Из кэша повторно": "Reused from cache", "Кэш страниц": "Page cache",
    "Линк PCIe": "PCIe link", "Партнёрская карта": "Partner card",
    "Время работы": "Uptime", "Обслужено запросов": "Requests served", "Запросов обслужено": "Requests served",
    "Токенов написано": "Tokens written", "Токенов промпта": "Prompt tokens",
    "Токенов / шаг": "Tokens / step", "Средн. генерация": "Avg generation", "Средн. нагрузка": "Avg load",
    "Средн. окно": "Avg window", "Средн. чтение": "Avg read", "Средн.": "Avg.",
    "Первый токен": "First token", "Ожидание": "TTFT", "Вывод": "Output",
    "Длительность": "Duration", "Скорость": "Speed", "Эндпоинт": "Endpoint", "Слот": "Slot",
    "Время": "Time", "ID": "ID", "Статус": "Status", "Инструмент": "Tool", "Инструменты": "Tools",
    "Сообщение": "Message", "Сообщения": "Messages", "Копировать": "Copy",
    "обязательный": "required", "необязательный": "optional",
    "Сервер": "Server", "сервер": "server", "движок": "engine",
    "Ответ": "Answer", "Рассуждение": "Reasoning", "Промпт": "Prompt",
    "Текущий запрос": "Current request", "Последний запрос": "Last request", "Недавние": "Recent",
    "Контекст": "Context", "Черновик (draft)": "Draft model", "Обращения к экспертам": "Expert accesses",
    "Токены по запросам": "Tokens per request",
    "Прочитано из промпта": "Read from prompt", "Сгенерировано": "Generated",
    "Каждая ячейка — 1/": "Each cell — 1/", " байт весов, окрашена по месту.": " of weights, colored by placement.",
    " обращений к экспертам последнего запроса, окрашена по месту обслуживания.": " of last-request expert accesses, colored by where served.",
    " экспертов, окрашена по месту (слоты VRAM против RAM).": " experts, colored by placement (VRAM vs RAM slots).",
    "Каждая ячейка — один эксперт: показано": "Each cell — one expert: showing",
    " из ": " of ", " показано": " shown",
    "Яркое: недавнее · Рамка: из RAM": "Bright: recent · Frame: from RAM",
    "Текущее окно": "Current window", "Всего токенов": "Total tokens",
    "Строк журнала ещё нет.": "No log lines yet.", "Строк:": "Lines:",
    "Журналы": "Logs", "Предупреждения+": "Warnings+",
    "Считаем с сегодняшнего дня": "Counting from today",
    "Итоги сброшены": "Totals reset", "Соединение закрыто": "Connection closed",
    "Парковка отклонена": "Parking rejected",
    "Чтение": "Reading", "Генерация": "Generating", "Готово": "Done", "Ошибка": "Error",
    "Ждём первый токен.": "Waiting for the first token.", "Текст не записан.": "Text was not recorded.",
    "Нет показаний GPU.": "No GPU readings.",
    "Частота SM · измеренная пропускная способность host→device · удержанных экспертов": "SM clock · measured host→device bandwidth · held experts",
    "Измеренная пропускная способность host→device": "Measured host→device bandwidth",
    "Кэшированный префикс": "Cached prefix", "последнее чтение": "last read", "последний запрос": "last request",
    "текущие итоги сохранятся в .prev.json": "current totals will be saved to .prev.json",
    "Сейчас": "Now", "сейчас": "now",
    "30 с": "30 s", "60 с": "60 s",
    "(макс за минуту)": "(max per minute)",
    "Выбрана модель — нажмите «Загрузить модель».": "A model is selected — click “Load model”.",
    "Сначала выберите модель.": "Select a model first.",
    "Сверить статус": "Refresh status", "Обновить": "Refresh",
    "Запустить": "Start", "Запустить роутер": "Start router",
    "двигатель запущен": "engine running", "движок запущен": "engine running",
    "движок не отвечает": "engine not responding", "движок остановлен": "engine stopped",
    "движок перезапущен": "engine restarted", "роутер без модели": "router without a model",
    "роутер запущен без модели": "router running without a model",
    "модель загружена": "model loaded", "модель выгружена": "model unloaded",
    "модель сменена": "model switched", "модель в VRAM": "model in VRAM",
    "модель выгружена, VRAM свободна": "model unloaded, VRAM free",
    "очередь пуста": "queue empty",
    "Запуск роутера: ": "Router start: ",
    "Скрипт запущен, но /health пока не ответил — смотрите вкладку «Журналы» на главной странице.": "Script started but /health has not answered yet — see the “Logs” tab on the home page.",
    "Стартовый скрипт запущен, но /health пока не ответил — смотрите вкладку «Журналы» на главной странице.": "Start script launched but /health has not answered yet — see the “Logs” tab on the home page.",
    "Установка/обновление компонентов": "Component install / update",
    "Установка/обновление": "Install / update",
    "Официальные релизы: пин-сборки сверяются по SHA256. Движок останавливается только при обновлении llama.cpp и CUDA; Slate обновляется без остановки движка.": "Official releases: pinned builds are verified with SHA256. The engine stops only when llama.cpp and CUDA are updated; Slate updates without stopping the engine.",
    "Проверяем компоненты…": "Checking components…",
    "Проверяем…": "Checking…",
    "установлено": "installed", "не установлено": "not installed",
    "есть обновление": "update available", "актуально": "up to date",
    "не удалось проверить": "check failed",
    "перезапускается": "restarting",
    "локальные изменения": "local changes",
    "расхождение с origin": "diverged from origin",
    "Установить": "Install", "Переустановить": "Reinstall",
    "Обновить компонент": "Update component", "Обновить пакеты": "Update packages",
    "Обновить до": "Update to", "Проверить обновление": "Check for updates",
    "Обновить и перезапустить": "Update and restart",
    "Откатить": "Roll back", "Применить и перезапустить": "Apply and restart",
    "обновление недоступно": "update is unavailable",
    "Самообновление": "Self-update", "Самообновление Slate": "Slate self-update",
    "Откат": "Rollback", "Откат Slate": "Slate rollback",
    "Применение": "Apply", "Применение Python": "Apply Python",
    "обновление не трогает движок и модель": "the update does not touch the engine or model",
    "панель перезапустится автоматически": "the panel restarts automatically",
    "если Python используется Slate, обновление применится при перезапуске панели (самообновление Slate)": "if Python is used by Slate, the update applies when the panel restarts (Slate self-update)",
    "Панель перезапустится; движок и модель не трогаются.": "The panel will restart; the engine and model are not touched.",
    "Обновление Slate не останавливает движок: модель продолжает работать.": "The Slate update does not stop the engine: the model keeps running.",
    "Файлы кода обновятся из архива релиза; настройки, состояние и логи сохранятся.": "Code files are updated from the release archive; settings, state and logs are preserved.",
    "Предыдущая версия сохранится для отката.": "The previous version is kept for rollback.",
    "Внимание: есть незакоммиченные изменения — обновление будет отклонено.": "Warning: there are uncommitted changes — the update will be refused.",
    "Настройки, модели и движок не затрагиваются; панель перезапустится.": "Settings, models and the engine are untouched; the panel will restart.",
    "Для git-установки рабочие файлы должны быть без незакоммиченных изменений.": "For a git install, tracked files must have no uncommitted changes.",
    "Подготовленный Python (runtime/python.new) станет основным.": "The staged Python (runtime/python.new) becomes the active runtime.",
    "Прежний Python сохранится в runtime/python.backup-<ts>.": "The previous Python is kept as runtime/python.backup-<ts>.",
    "перезапуск… панель вернётся через несколько секунд": "restarting… the panel will be back in a few seconds",
    "панель снова на связи": "the panel is back online",
    "панель не вернулась за 90 секунд — проверьте logs/update.log": "the panel did not come back within 90 seconds — check logs/update.log",
    "Обновляем и перезапускаем…": "Updating and restarting…",
    "Откатываем…": "Rolling back…",
    "Перезапускаем панель…": "Restarting the panel…",
    "Запускаем установку…": "Starting the installation…",
    "пин": "pin", "доступно": "available", "обновления": "updates",
    "последняя версия": "latest version",
    "Пакеты Python": "Python packages",
    "движок GGUF: llama-server": "GGUF engine: llama-server",
    "внешний движок (stock CLI)": "external engine (stock CLI)",
    "рантайм Slate и движка": "runtime for Slate and the engine",
    "панель и сервер": "panel and server",
    "при обновлении движок останавливается": "the engine is stopped during the update",
    "bin/ сохраняется в bin.backup-<ts>": "bin/ is kept as bin.backup-<ts>",
    "обновление останавливает Strata CLI": "the update stops the Strata CLI",
    "tools/strata сохраняется в backup": "tools/strata is kept as a backup",
    "если Python используется Slate, обновление применится при перезапуске панели (самообновление Slate)": "if Python is used by Slate, the update applies when the panel restarts (Slate self-update)",
    "трей перезапустится после обновления pystray/Pillow": "the tray restarts after pystray/Pillow is updated",
    "Подтвердите установку": "Confirm installation", "Установка компонента": "Component installation",
    "Движок будет остановлен, bin/ сохранится в bin.backup-<ts>.": "The engine will be stopped; bin/ will be kept as bin.backup-<ts>.",
    "Strata будет остановлена, tools/strata сохранится в backup.": "Strata will be stopped; tools/strata will be kept as a backup.",
    "Python будет заменён; если он используется Slate, обновление применится при перезапуске панели.": "Python will be replaced; if it is used by Slate, the update applies when the panel restarts.",
    "Пакеты будут установлены через pip. Трей перезапустится.": "Packages will be installed with pip. The tray will restart.",
    "CUDA (runtime llama.cpp)": "CUDA (llama.cpp runtime)",
    "cudart/cublas DLL для GPU-оффлоада; без них llama.cpp работает в CPU-режиме": "cudart/cublas DLLs for GPU offload; without them llama.cpp runs in CPU mode",
    "обновление останавливает движок (DLL заняты llama-server)": "the update stops the engine (the DLLs are held by llama-server)",
    "cudart/cublas DLL сохраняются в bin.backup-<ts>": "cudart/cublas DLLs are kept in bin.backup-<ts>",
    "ggml-cuda.dll приходит со сборкой llama.cpp": "ggml-cuda.dll ships with the llama.cpp build",
    "Движок будет остановлен: DLL CUDA заняты работающим llama-server.": "The engine will be stopped: the CUDA DLLs are held by a running llama-server.",
    "Прежние cudart/cublas DLL сохранятся в bin.backup-<ts>.": "The previous cudart/cublas DLLs are kept in bin.backup-<ts>.",
    "После установки движок не запустится сам: загрузите модель, чтобы поднять llama.cpp.": "The engine does not start after the install: load a model to bring llama.cpp up.",
    "GitHub может не отдать digest ассета: тогда целостность latest-сборки не проверяется (будет предупреждение в задаче).": "GitHub may omit the asset digest: the latest build is then not verified (the job shows a warning).",
    "Пин-сборка сверяется по SHA256 из installer/pins.json.": "The pinned build is verified with SHA256 from installer/pins.json.",
    "Запускаем установку…": "Starting installation…",
    "Задача компонента: ": "Component job: ", "Проверка обновлений: ": "Update check: ",
    "Не удалось получить компоненты: ": "Could not load components: ",
    "Ошибка: ": "Error: ",
    "проверка завершена": "check finished", "проверка завершена с ошибками": "check finished with errors",
    "Удалить движок": "Delete engine", "Удаление движка": "Engine removal",
    "нет сборки": "no build", "активный движок": "active engine",
    "Движок удалён: ": "Engine deleted: ", "Удаляем движок…": "Deleting the engine…",
    "Каталог движка будет удалён": "The engine directory will be removed",
    "Модели, настройки и общие CUDA DLL (cudart/cublas в bin/) не затрагиваются.": "Models, settings and the shared CUDA DLLs (cudart/cublas in bin/) are not touched.",
    "Рабочий слот bin/ удалить нельзя.": "The bin/ serving slot cannot be removed.",
    "Движок можно поставить заново со страницы компонентов.": "The engine can be installed again from the components page.",
    "движок, которым Slate запустит текущую модель": "the engine Slate will use for the current model",
    "отдельный каталог engines/upstream: модель не прерывается": "separate engines/upstream directory: the model is not interrupted",
    "общие CUDA DLL (cudart/cublas) берутся из bin/": "shared CUDA DLLs (cudart/cublas) come from bin/",
    "удаление движка не трогает модели и bin/": "removing the engine touches neither models nor bin/",
    "официальных Windows-сборок нет (релиз t0002 без ассетов)": "no official Windows builds (release t0002 has no assets)",
    "слот остаётся в реестре: установка недоступна": "the slot stays in the registry: installation is unavailable",
    "нет сборки: ik_llama.cpp не публикует Windows-релизы": "no build: ik_llama.cpp publishes no Windows releases",
    "llama.cpp · PrismML": "llama.cpp · PrismML", "llama.cpp · upstream": "llama.cpp · upstream",
    "движок GGUF (форк PrismML, слот bin/): llama-server": "GGUF engine (PrismML fork, bin/ slot): llama-server",
    "официальная сборка ggml-org в engines/upstream": "official ggml-org build in engines/upstream",
    "ikawrakow/ik_llama.cpp: официальных Windows-сборок нет": "ikawrakow/ik_llama.cpp: no official Windows builds",
    "Движок": "Engine", "любой": "any", "PrismML (PQ2_0/PTQ1_0)": "PrismML (PQ2_0/PTQ1_0)",
    "Strata (.strata)": "Strata (.strata)",
    /* подсказка о движке при загрузке модели (pre-flight по заголовку GGUF) */
    "Переключить движок": "Switch engine", "Скачать движок": "Download engine",
    "по метаданным": "from metadata",
    "Движок определён по метаданным Hugging Face (теги и имена квантов): типы тензоров в GGUF HF не отдаёт. Точно — только Strata, по расширению .strata.": "The engine is inferred from Hugging Face metadata (tags and quant names): HF does not expose GGUF tensor types. Only Strata is exact, by the .strata extension.",
    "Не удалось начать установку движка: ": "Could not start the engine installation: ",
    "Установка движка ": "Engine installation ",
    "Переключить движок": "Switch engine", "Переключение движка": "Engine switch",
    "Переключить": "Switch", "Переключить на": "Switch to", "Установить движок": "Install engine",
    "Переключаем движок…": "Switching the engine…",
    "Движок сервера станет: ": "The server engine becomes: ",
    "Модель и текущий сервер не перезапускаются: новый движок применится при следующей загрузке модели.": "The model and the running server are not restarted: the new engine applies the next time a model is loaded.",
    "Активный движок удалить нельзя.": "The active engine cannot be deleted.",
    "Движок удалён: ": "Engine deleted: ",
    "Не удалось выполнить с движком: ": "Could not apply the engine action: ",
    "PrismML": "PrismML", "llama.cpp upstream": "llama.cpp upstream",
    "Читается форком PrismML (PQ2_0/PTQ1_0/PQ2_0M)": "Read by the PrismML fork (PQ2_0/PTQ1_0/PQ2_0M)",
    "Читается официальной сборкой upstream llama.cpp": "Read by the official upstream llama.cpp build",
    "ik_llama.cpp: официальных Windows-сборок нет": "ik_llama.cpp: no official Windows builds",
    "У ik_llama.cpp нет официальных сборок и закреплённых квантов в реестре: модели для него в выдаче Hugging Face не определить. Слот помечен «нет сборки» в «Компонентах».": "ik_llama.cpp has no official builds and no fixed quants in the registry, so Hugging Face results cannot be attributed to it. The slot is marked 'no build' on the Components page.",
    "Под фильтр по движку «": "Nothing matches the engine filter '",
    "» ничего не подошло: измените запрос или страницу.": "': change the query or page."
  };

  var FRAG = [
    ["не влезает в VRAM", "doesn't fit in VRAM"], ["влезает в VRAM", "fits in VRAM"],
    ["влезает (VRAM+RAM)", "fits (VRAM+RAM)"], ["не влезает", "doesn't fit"], ["влезает", "fits"],
    ["не видна", "not visible"], ["видна", "visible"], ["виден", "visible"],
    ["нет загруженных моделей", "no loaded models"], ["нет локальных моделей", "no local models"],
    ["не удалось", "failed"], ["Не удалось", "Failed"],
    ["запаса нет", "no headroom left"], ["на шине чужая нагрузка", "the bus carries other load"],
    ["не в ядро", "not the core"], ["упирается в шину", "is bus-bound"],
    ["возможен CUDA OOM при догрузке графов", "possible CUDA OOM when graphs load"],
    ["Следите за прогревом на панели", "Watch warm-up on the home page"],
    ["подождали", "waited"], ["Следите", "Watch"], ["смотрите", "see"],
    ["токенов промпта", "prompt tokens"], ["токенов написано", "tokens written"],
    ["Первый токен", "First token"], ["первый токен", "first token"],
    ["Ждём первый", "Waiting for the first"],
    ["последний запрос", "last request"], ["Текущий запрос", "Current request"],
    ["Обращения к экспертам", "Expert accesses"], ["обращений к экспертам", "expert accesses"],
    ["Каждая ячейка", "Each cell"], ["один эксперт", "one expert"],
    ["байт весов", "of weights"], ["месту обслуживания", "where served"],
    ["слоты VRAM против RAM", "VRAM vs RAM slots"], ["месту", "placement"],
    ["окрашена по", "colored by"], ["окрашена", "colored"],
    ["Яркость", "Brightness"], ["яркое", "bright"], ["Тёмная рамка", "Dark frame"],
    ["обращение в RAM", "RAM access"], ["обращений", "accesses"], ["обращение", "access"],
    ["удержанных", "held"], ["удержан", "held"],
    ["пропускная способность", "bandwidth"], ["Измеренная", "Measured"], ["измеренная", "measured"],
    ["частота SM", "SM clock"], ["Частота", "Clock"],
    ["показан", "shown"], ["показано", "shown"], ["Показано", "Shown"],
    ["скрыт", "hidden"], ["скрыты", "hidden"], ["скрыто", "hidden"],
    ["текущие итоги сохранятся", "current totals will be saved"],
    ["сохранятся в", "will be saved to"], ["Итоги сброшены", "Totals reset"],
    ["Соединение закрыто", "Connection closed"],
    ["Считаем с сегодняшнего дня", "Counting from today"],
    ["обязательный", "required"], ["необязательный", "optional"],
    ["Ключ API", "API key"], ["ключ", "key"], ["ключа", "key"], ["ключу", "key"],
    ["рассуждение", "reasoning"], ["Рассуждение", "Reasoning"], ["рассуждения", "reasoning"],
    ["промпт", "prompt"], ["Промпт", "Prompt"], ["промпта", "prompt"],
    ["сообщение", "message"], ["сообщения", "messages"], ["Сообщения", "Messages"],
    ["инструмент", "tool"], ["инструменты", "tools"], ["Инструменты", "Tools"],
    ["вызовы", "calls"], ["вызов", "call"],
    ["текст не записан", "text was not recorded"], ["Текст не записан", "Text was not recorded"],
    ["тело как пришло", "body as received"], ["Тело как пришло", "Body as received"],
    ["обрезано в этом представлении", "truncated in this view"],
    ["Тело JSON, которым ответил сервер", "JSON body the server replied with"],
    ["Выполняется уже", "Running for"], ["Затем", "Then"], ["со скоростью", "at a rate of"],
    ["токенов со скоростью", "tokens at a rate of"], ["токенов", "tokens"],
    ["токена", "token"], ["токен", "token"], ["Токенов", "Tokens"],
    ["запросов", "requests"], ["запроса", "request"], ["запрос", "request"], ["Запросов", "Requests"],
    ["диалогов", "dialogs"], ["диалога", "dialog"], ["диалог", "dialog"],
    ["строк журнала", "log lines"], ["строк", "lines"], ["строка", "line"], ["строки", "lines"], ["Строк", "Lines"],
    ["экспертов на SSD", "experts on SSD"], ["экспертов", "experts"], ["эксперта", "expert"], ["эксперт", "expert"],
    ["медленнее генерация", "slower generation"], ["генерация", "generation"], ["Генерация", "Generation"],
    ["генерации", "generation"], ["Генерации", "Generation"], ["генерацию", "generation"],
    ["свободно", "free"], ["свободен", "free"], ["свободна", "free"], ["свободного", "free"], ["Свободно", "Free"],
    ["свободное место", "free space"], ["место на диске", "space on disk"],
    ["занято", "busy"], ["занят", "busy"], ["занята", "busy"],
    ["слотов", "slots"], ["слота", "slot"], ["слот", "slot"], ["Слот", "Slot"],
    ["файлов", "files"], ["файла", "file"], ["файл", "file"], ["Файл", "File"],
    ["шардов", "shards"], ["шарда", "shards"],
    ["ГиБ", "GiB"], ["МБ/с", "MB/s"], ["КБ", "KB"], ["МБ", "MB"],
    ["моделей", "models"], ["Моделей", "Models"], ["модели", "model"], ["Модели", "Models"],
    ["моделью", "model"], ["модель", "model"], ["Модель", "Model"], ["модели не найдено", "no models found"],
    ["контекст сервера", "server context"], ["контекста", "context"], ["контекст", "context"], ["Контекст", "Context"],
    ["скорость", "speed"], ["скорости", "speed"], ["Скорость", "Speed"],
    ["чтение", "reading"], ["Чтение", "Reading"], ["прочитано из промпта", "read from prompt"],
    ["Прочитано", "Read"], ["прочитано", "read"], ["прочитать", "read"],
    ["сгенерировано", "generated"], ["Сгенерировано", "Generated"],
    ["загрузка", "loading"], ["загрузки", "loading"], ["Загрузка", "Loading"],
    ["загрузить", "load"], ["Загрузить", "Load"], ["загружена", "loaded"], ["загружено", "loaded"],
    ["Загружено", "Loaded"], ["загружается", "loading"], ["Загружается", "Loading"],
    ["загружаем", "loading"], ["выгрузка", "unload"], ["выгрузить", "unload"], ["Выгрузить", "Unload"],
    ["выгружена", "unloaded"], ["выгружено", "unloaded"], ["Выгружено", "Unloaded"],
    ["ошибка", "error"], ["ошибки", "errors"], ["ошибку", "error"], ["ошибок", "errors"], ["Ошибка", "Error"],
    ["Сначала исправьте ошибки", "Fix errors first"], ["Сначала исправьте", "Fix first"],
    ["исправьте", "fix"], ["Исправьте", "Fix"],
    ["Внимание", "Warning"], ["внимание", "warning"],
    ["готово", "done"], ["Готово", "Done"],
    ["настройки модели", "model settings"], ["настройки", "settings"], ["Настройки", "Settings"],
    ["настройку", "settings"], ["настроек", "settings"],
    ["параметров", "parameters"], ["параметра", "parameter"], ["параметры", "parameters"], ["параметр", "parameter"],
    ["Параметров", "Parameters"], ["Параметры", "Parameters"],
    ["группа", "group"], ["группы", "group"], ["Группы", "Groups"],
    ["палитра", "palette"], ["Палитра", "Palette"],
    ["разделы", "sections"], ["раздела", "section"], ["Раздел", "Section"], ["раздел", "section"],
    ["вкладка", "tab"], ["вкладку", "tab"], ["вкладке", "tab"], ["Вкладка", "Tab"],
    ["на главной странице", "on the home page"], ["на главной", "on the home page"],
    ["Главная", "Home"], ["главная", "home"], ["главную", "home"], ["главной", "home"],
    ["Панель управления", "Control panel"], ["панель", "panel"], ["Панель", "Home"],
    ["журналы", "logs"], ["журнала", "log"], ["журналов", "logs"], ["журнал", "log"], ["Журналы", "Logs"],
    ["движок", "engine"], ["движка", "engine"], ["движке", "engine"], ["Движок", "Engine"],
    ["двигатель", "engine"],
    ["роутер", "router"], ["роутера", "router"], ["Роутер", "Router"],
    ["сервер", "server"], ["сервера", "server"], ["Сервер", "Server"],
    ["процесс", "process"], ["процесса", "process"],
    ["кэш", "cache"], ["кэша", "cache"], ["Кэш", "Cache"], ["кэшированный", "cached"], ["Кэшированный", "Cached"],
    ["префикс", "prefix"],
    ["квант", "quant"], ["кванта", "quant"], ["кванты", "quants"], ["квантов", "quants"], ["Квант", "Quant"],
    ["схема", "schema"], ["схемы", "schema"], ["Схема", "Schema"],
    ["пресет", "preset"], ["пресеты", "presets"], ["Пресеты", "Presets"],
    ["флаг", "flag"], ["флаги", "flags"], ["флага", "flag"], ["флагами", "flags"], ["Флаг", "Flag"],
    ["память", "memory"], ["памяти", "memory"], ["Память", "Memory"],
    ["диск", "disk"], ["диска", "disk"], ["Диск", "Disk"],
    ["папка", "folder"], ["папку", "folder"], ["папки", "folder"], ["Папка", "Folder"], ["папке", "folder"],
    ["путь", "path"], ["пути", "path"],
    ["проверка", "check"], ["проверить", "check"], ["Проверьте", "Check"], ["проверьте", "check"],
    ["запуск", "start"], ["Запуск", "Start"], ["запустить", "start"], ["Запустить", "Start"],
    ["запускается", "starting"], ["запущен", "running"], ["запущена", "running"], ["запущено", "started"],
    ["остановлен", "stopped"], ["остановлена", "stopped"], ["остановить", "stop"], ["Остановить", "Stop"],
    ["перезапуск", "restart"], ["перезапустить", "restart"], ["Перезапустить", "Restart"],
    ["команда", "command"], ["команды", "command"], ["Команда", "Command"],
    ["скрипт", "script"], ["скрипта", "script"], ["Скрипт", "Script"],
    ["размер", "size"], ["размера", "size"], ["Размер", "Size"], ["размеры", "sizes"],
    ["время", "time"], ["времени", "time"], ["Время", "Time"],
    ["сегодня", "today"], ["сейчас", "now"], ["Сейчас", "Now"],
    ["недавнее", "recent"], ["Недавние", "Recent"], ["недавно", "recently"],
    ["последние", "latest"], ["последняя", "last"], ["последнее", "last"], ["Последний", "Last"],
    ["последний", "last"], ["последних", "latest"],
    ["текущий", "current"], ["текущая", "current"], ["текущее", "current"], ["текущие", "current"], ["Текущая", "Current"],
    ["новый", "new"], ["новая", "new"], ["новое", "new"], ["новых", "new"], ["Новая", "New"],
    ["первый", "first"], ["первая", "first"],
    ["общие", "common"], ["общая", "common"], ["Общие", "Common"], ["общий", "common"],
    ["базовый", "base"], ["базовая", "base"], ["базового", "base"], ["Базовый", "Base"],
    ["следующий", "next"], ["следующая", "next"],
    ["предыдущий", "previous"],
    ["выбор", "selection"], ["выбрать", "select"], ["Выбрать", "Select"],
    ["выбрана", "selected"], ["выбранный", "selected"], ["выбранная", "selected"], ["выбранной", "selected"],
    ["выбрано", "selected"], ["Выбрана", "Selected"], ["Выбранная", "Selected"],
    ["сохранить", "save"], ["Сохранить", "Save"], ["сохранены", "saved"], ["сохранён", "saved"],
    ["сохранена", "saved"], ["сохранение", "saving"], ["несохранённые", "unsaved"],
    ["записать", "write"], ["Записать", "Write"], ["записан", "written"], ["записывать", "write"],
    ["применить", "apply"], ["Применить", "Apply"], ["применён", "applied"],
    ["отмена", "cancel"], ["отменить", "cancel"], ["Отменить", "Cancel"], ["Отмена", "Cancel"],
    ["удалить", "delete"], ["Удалить", "Delete"], ["удалён", "deleted"], ["удалятся", "are deleted"],
    ["копировать", "copy"], ["Копировать", "Copy"], ["скопирована", "copied"], ["скопировать", "copy"],
    ["скачивание", "downloading"], ["Скачивание", "Downloading"], ["скачать", "download"], ["Скачать", "Download"],
    ["скачивается", "downloading"], ["скачан", "downloaded"],
    ["установка", "installation"], ["Установка", "Setup"], ["установить", "install"],
    ["установлен", "installed"], ["установлена", "installed"],
    ["нажмите", "click"], ["Нажмите", "Click"], ["клик", "click"],
    ["откройте", "open"], ["открыть", "open"], ["Откройте", "Open"], ["открыл", "opened"],
    ["подождите", "wait"], ["подождали", "waited"],
    ["ожидание", "waiting"], ["Ожидание", "TTFT"],
    ["ответ", "answer"], ["Ответ", "Answer"], ["ответил", "replied"], ["ответа", "answer"],
    ["пустой", "empty"], ["пустая", "empty"], ["пустое", "empty"], ["пуста", "empty"], ["Пустой", "Empty"],
    ["доступен", "available"], ["недоступен", "unavailable"], ["недоступна", "unavailable"], ["доступна", "available"],
    ["включён", "enabled"], ["отключён", "disabled"], ["выключен", "off"],
    ["активен", "active"], ["активна", "active"], ["активные", "active"], ["Активен", "Active"],
    ["занят", "busy"], ["Занят", "Busy"], ["занята", "busy"],
    ["простой", "idle"], ["Простой", "Idle"], ["простоя", "idle"],
    ["спит", "sleeping"], ["Спит", "Sleeping"],
    ["офлайн", "offline"], ["Офлайн", "Offline"],
    ["прогрев", "warm-up"], ["прогревом", "warm-up"],
    ["секунд", "seconds"], ["секунды", "seconds"], ["сек", "s"],
    ["минут", "min"], ["минуты", "min"], ["мин", "min"],
    ["часов", "hours"], ["часа", "hour"], ["час", "hour"],
    ["дней", "days"], ["дня", "day"], ["день", "day"],
    ["недель", "weeks"], ["неделя", "week"],
    ["месяцев", "months"], ["месяц", "month"],
    ["года", "year"], ["год", "year"],
    ["процентов", "percent"], ["процент", "percent"],
    ["ядро", "core"], ["ядра", "core"], ["ядер", "cores"],
    ["шина", "bus"], ["шине", "bus"], ["шину", "bus"], ["шины", "bus"], ["Шина", "Bus"],
    ["поток", "stream"],
    ["весов", "weights"], ["веса", "weights"],
    ["яркость", "brightness"], ["Яркость", "Brightness"],
    ["рамка", "frame"], ["рамку", "frame"], ["Рамка", "Frame"],
    ["цвет", "color"], ["цвета", "color"], ["Цвет", "Color"],
    ["среднее", "average"], ["средний", "average"], ["средняя", "average"], ["Средн", "Avg"],
    ["макс", "max"], ["максимум", "max"], ["Максимум", "Maximum"],
    ["минимум", "min"],
    ["пик", "peak"],
    ["итоги", "totals"], ["итог", "total"], ["Итого", "Total"], ["итого", "total"],
    ["стоимость", "cost"], ["Стоимость", "Cost"], ["цена", "price"], ["цены", "prices"], ["Цены", "Prices"],
    ["вход", "input"], ["выход", "output"], ["Вход", "Input"], ["Выход", "Output"],
    ["сессия", "session"], ["сессии", "session"],
    ["пользователь", "user"],
    ["система", "system"], ["системы", "system"], ["Система", "System"],
    ["машина", "machine"], ["машину", "machine"], ["машине", "machine"], ["Машина", "Machine"],
    ["железо", "hardware"], ["железа", "hardware"],
    ["профиль", "profile"], ["профиля", "profile"], ["профили", "profiles"], ["профилем", "profile"], ["Профиль", "Profile"],
    ["дефолт", "default"], ["дефолты", "defaults"], ["Дефолт", "Default"],
    ["черновик", "draft"], ["черновика", "draft"], ["Черновик", "Draft"],
    ["основной", "main"], ["основная", "main"], ["основные", "main"], ["Основная", "Main"],
    ["вспомогательные", "auxiliary"], ["вспомогательный", "auxiliary"],
    ["локальный", "local"], ["локальная", "local"], ["локальные", "local"], ["Локальные", "Local"], ["Локальный", "Local"],
    ["внешний", "external"],
    ["полный", "full"], ["полная", "full"], ["полностью", "fully"],
    ["частичный", "partial"],
    ["точный", "exact"], ["точные", "exact"], ["Точные", "Exact"],
    ["режим", "mode"], ["режима", "mode"], ["режиме", "mode"], ["Режим", "Mode"],
    ["сбалансированный", "balanced"], ["Сбалансированный", "Balanced"],
    ["качество", "quality"], ["качества", "quality"], ["Качество", "Quality"],
    ["бюджет", "budget"], ["бюджета", "budget"],
    ["запас", "headroom"], ["запаса", "headroom"], ["Запас", "Headroom"],
    ["возможен", "possible"], ["может", "may"], ["можно", "can"],
    ["нужен", "needed"], ["нужно", "needed"], ["надо", "needed"],
    ["дифф", "diff"], ["Дифф", "Diff"],
    ["шаг", "step"], ["шага", "step"], ["шаге", "step"], ["Шаг", "Step"], ["шагу", "step"],
    ["сортировка", "sorting"], ["Сортировка", "Sorting"],
    ["фильтр", "filter"], ["фильтра", "filter"], ["Фильтр", "Filter"],
    ["поиск", "search"], ["Поиск", "Search"], ["поиска", "search"],
    ["найти", "find"], ["найтись", "be found"], ["нашлось", "found"], ["найдено", "found"], ["Найдено", "Found"],
    ["показать", "show"], ["Показать", "Show"],
    ["свернуть", "collapse"], ["Свернуть", "Collapse"], ["развернуть", "expand"], ["Развернуть", "Expand"],
    ["читать", "read"], ["Читать", "Read"],
    ["написано", "written"], ["Написано", "Written"],
    ["обращения", "accesses"], ["обращение", "access"], ["Обращения", "Accesses"],
    ["обслуживания", "serving"], ["обслуживание", "serving"],
    ["частота", "frequency"], ["Частота", "Frequency"],
    ["лимит", "limit"], ["лимита", "limit"], ["Лимит", "Limit"],
    ["пробел", "space"],
    ["сканировать", "scan"], ["сканируем", "scanning"],
    ["просканировать", "scan"], ["Сканируем", "Scanning"],
    ["измерение", "measurement"], ["измеряем", "measuring"], ["Измеряем", "Measuring"],
    ["измеренная", "measured"], ["измерьте", "measure"], ["измерить", "measure"],
    ["подбор", "fit"], ["подбора", "fit"], ["Подбор", "Fit"],
    ["посчитать", "compute"], ["считаем", "computing"], ["Считаем", "Computing"],
    ["работает", "works"], ["работают", "work"],
    ["занимает", "uses"], ["занимают", "use"],
    ["занять", "take"],
    ["сеть", "network"], ["сети", "network"], ["Сеть", "Network"],
    ["рестарт", "restart"], ["Рестарт", "Restart"],
    ["перезагрузить", "restart"], ["Перезагрузить", "Restart"],
    ["обновить", "refresh"], ["Обновить", "Refresh"], ["Обновление", "Refresh"], ["обновление", "refresh"],
    ["сверить", "refresh"], ["Сверить", "Refresh"],
    ["статус", "status"], ["Статус", "Status"],
    ["детали", "details"], ["Детали", "Details"], ["подробнее", "details"], ["Подробнее", "Details"],
    ["заголовок", "heading"],
    ["кнопка", "button"], ["Кнопка", "Button"], ["кнопку", "button"], ["кнопкой", "button"],
    ["список", "list"], ["списка", "list"], ["Список", "List"],
    ["позиция", "position"],
    ["тренды", "trending"], ["Тренды", "Trending"],
    ["шаг", "step"],
    ["источник", "source"],
    ["уровень", "level"], ["уровня", "level"],
    ["строка", "line"],
    ["запрос", "request"],
    ["ответил", "replied"],
    ["ждём", "waiting"], ["Ждём", "Waiting"],
    ["уже", "already"],
    ["только", "only"],
    ["ещё", "still"], ["еще", "still"],
    ["пока", "yet"],
    ["или", "or"],
    ["и", "and"],
    ["не", "not"],
    ["нет", "no"],
    ["при", "with"],
    ["для", "for"],
    ["под", "under"], ["над", "over"], ["про", "about"],
    ["без", "without"],
    ["после", "after"], ["перед", "before"],
    ["сейчас", "now"],
    ["из", "of"],
    ["от", "from"], ["до", "to"], ["у", "at"],
    ["в", "to"], ["во", "to"], ["на", "on"],
    ["по", "by"],
    ["за", "for"],
    ["к", "to"],
    ["о", "about"], ["об", "about"]
  ];

  /* добавки по итогам DOM-сканирования страниц (EN-режим): точные строки + фрагменты */
  Object.assign(EXACT, {
    "Простаивает": "Idle", "API-ключ": "API key", "Точки подключения": "Endpoints", "Создать ключ": "Create key", "Отозвать и выпустить новый": "Revoke and issue new", "Скрыть": "Hide", "Показать": "Show", "Подключиться": "Connect", "Связь есть": "Connected",
    "Железо": "Hardware", "Очередь": "Queue", "Все": "All", "Ошибки": "Errors",
    "СЕРВЕР": "SERVER", "ДВИЖОК": "ENGINE", "вывод": "Output",
    "Разделы Slate": "Slate sections", "Состояние и управление": "Status and controls",
    "Подробности": "Details", "Источник лога": "Log source", "Уровень лога": "Log level",
    "очередь пуста": "queue is empty", "На GPU": "On GPU",
    "Загруженные модели": "Loaded models", "Открыть журналы (L)": "Open logs (L)",
    "О программе Slate": "About Slate",
    "Каждый запрос с вводом, ответом и рассуждением": "Every request with prompt, reply and reasoning",
    "Запросов ещё не было": "No requests yet", "Недавние запросы": "Recent requests",
    "Лучшее с момента старта сервера": "Best since server start", "Итоги": "Totals",
    "Время чтения": "Read time", "Аптайм": "Uptime",
    "Попадание в prefix-cache": "Prefix-cache hits",
    "Filter: src:eng lvl:err area:common слово": "Filter: src:eng lvl:err area:common word"
  });
  FRAG.push(
    ["занято", "used"], ["слоты", "slots"], ["есть", "has"], ["минуту", "min"],
    ["предупреждения", "warnings"], ["предупреждений", "warnings"], ["предупр.", "warnings"],
    ["очередь пуста", "queue is empty"], ["ожидающих обработки", "waiting to be processed"],
    ["нет", "none"], ["чтение", "read"], ["(макс за минуту)", "(max in the last minute)"],
    ["макс за минуту", "max in the last minute"],
    ["без", "without"], ["открыть", "open"], ["открыто", "open"],
    ["выбранную", "selected"], ["выбранная", "selected"], ["выбранной", "selected"],
    ["выбранного", "selected"], ["выбранные", "selected"],
    ["сначала", "first"], ["затем", "then"], ["грузится", "loads"],
    ["не умеет", "cannot"], ["умеет", "can"], ["живого процесса", "live process"],
    ["поэтому движок будет остановлен", "so the engine will be stopped"],
    ["будет остановлен", "will be stopped"], ["остановить", "stop"],
    ["освободятся", "will be freed"], ["пустой роутер", "empty router"],
    ["всего с", "since"], ["Всего с", "Since"],
    ["строки", "lines"], ["слов", "words"], ["слово", "word"],
    ["Слоты", "Slots"], ["Железо", "Hardware"], ["Очередь", "Queue"],
    ["простаивает", "idle"], ["подключиться", "connect"], ["подключить", "connect"],
    ["подключено", "connected"], ["подключён", "connected"],
    ["выход", "output"], ["ввод", "input"], ["вводом", "prompt"], ["ответом", "reply"]
  );

  /* Полный словарь слов интерфейса (DOM-скан: ни одного русского слова не должно остаться). */
  FRAG.push(
    ["эксперты", "experts"], ["рестарта", "restart"], ["мастер", "wizard"], ["её", "its"],
    ["подключение", "connection"], ["где", "where"], ["значения", "values"], ["назад", "back"],
    ["это", "this"], ["здесь", "here"], ["бэкап", "backup"], ["продолжит", "will continue"],
    ["сам", "itself"], ["драйвер", "driver"], ["инструмента", "tool"], ["млн", "M"],
    ["загрузит", "will load"], ["вместе", "together"], ["требуется", "required"],
    ["применение", "applying"], ["заново", "again"], ["машины", "machine"], ["далее", "next"],
    ["новыми", "new"], ["ток", "tok"], ["мс", "ms"], ["трафик", "traffic"],
    ["удалась", "succeeded"], ["связи", "connection"], ["этого", "this"], ["но", "but"],
    ["загрузится", "will load"], ["списке", "list"], ["поднимаем", "bringing up"],
    ["скачайте", "download"], ["каталога", "catalog"], ["скопировано", "copied"],
    ["драфт", "draft"], ["буфер", "buffer"], ["ней", "it"], ["этой", "this"], ["нельзя", "cannot"],
    ["этим", "this"], ["сервером", "server"], ["кнопки", "button"], ["живёт", "live"],
    ["локально", "locally"], ["подтвердить", "confirm"], ["задавать", "set"],
    ["редактируются", "edited"], ["ключевые", "key"], ["берутся", "taken"],
    ["команду", "command"], ["покажет", "will show"], ["потом", "then"], ["работать", "work"],
    ["формат", "format"], ["создан", "created"], ["перезаписан", "overwritten"],
    ["старыми", "old"], ["поднят", "up"], ["получат", "will get"],
    ["прервутся", "will be interrupted"], ["перезапускается", "restarting"],
    ["показывает", "shows"], ["анализ", "analysis"], ["компьютера", "computer"],
    ["тип", "type"], ["графы", "graphs"], ["выше", "above"], ["заголовку", "header"],
    ["вашей", "your"], ["что", "what"], ["запись", "write"], ["лучшая", "best"],
    ["кэше", "cache"], ["слотах", "slots"], ["принято", "accepted"], ["цифры", "numbers"],
    ["приём", "receiving"], ["отклонено", "rejected"], ["старейшие", "oldest"],
    ["самый", "most"], ["запарковано", "parked"], ["мощность", "power"], ["вт", "W"],
    ["прочее", "other"], ["снова", "again"], ["фильтры", "filters"], ["сколько", "how many"],
    ["лайм", "Lime"], ["действие", "action"], ["результат", "result"], ["смена", "switching"],
    ["выгружать", "unload"], ["запустится", "will start"], ["эта", "this"], ["слоёв", "layers"],
    ["положите", "put"], ["чтобы", "to"], ["другой", "another"], ["токену", "token"],
    ["загрузке", "loading"], ["умолчанию", "default"], ["расширенный", "advanced"],
    ["найден", "found"], ["подставлен", "inserted"], ["обмена", "exchange"],
    ["будут", "will be"], ["метаданные", "metadata"], ["записываем", "writing"],
    ["останавливаем", "stopping"], ["выполнен", "done"], ["основную", "main"],
    ["рекомендуемый", "recommended"], ["настройками", "settings"], ["его", "its"],
    ["полоса", "band"], ["состояния", "state"], ["датчики", "sensors"], ["живут", "live"],
    ["установленные", "installed"], ["подставит", "will insert"], ["потребует", "will require"],
    ["кванту", "quant"], ["подтверждение", "confirmation"], ["очистить", "clear"],
    ["содержание", "contents"], ["перемещение", "move"], ["вкладки", "tabs"],
    ["копирование", "copying"], ["сгруппированные", "grouped"], ["смыслу", "meaning"],
    ["объяснением", "explanation"], ["каждого", "each"], ["значение", "value"],
    ["применит", "will apply"], ["свой", "its"], ["почти", "almost"], ["вступают", "take effect"],
    ["силу", "effect"], ["сэмплинг", "sampling"], ["ниже", "below"], ["лишь", "only"],
    ["клиентов", "clients"], ["которые", "that"], ["прислали", "sent"], ["свои", "their"],
    ["запросе", "request"], ["база", "base"], ["название", "name"], ["справки", "help"],
    ["которой", "which"], ["показаны", "shown"], ["остальные", "the rest"], ["конфига", "config"],
    ["контроль", "control"], ["вернитесь", "go back"], ["другую", "another"],
    ["мастере", "wizard"], ["запишет", "will write"], ["оставит", "will leave"],
    ["останавливает", "stops"], ["подхватит", "will pick up"], ["когда", "when"], ["тот", "that"],
    ["встанет", "will become"], ["записи", "writes"], ["станет", "becomes"],
    ["каноническим", "canonical"], ["длинные", "long"], ["одному", "one"], ["строку", "line"],
    ["обычно", "usually"], ["заплатит", "will pay"], ["ваш", "your"], ["компьютер", "computer"],
    ["анализирует", "analyses"], ["предлагает", "suggests"], ["собирает", "builds"],
    ["связку", "bundle"], ["применяется", "applied"], ["вашего", "your"],
    ["подтверждения", "confirmation"], ["финальный", "final"], ["расчёт", "calculation"],
    ["пишет", "writes"], ["замеры", "measurements"], ["перепроверить", "recheck"],
    ["задаёт", "sets"], ["посчитает", "will calculate"], ["агентной", "agent"],
    ["крайностей", "extremes"], ["большой", "big"], ["максимальный", "maximum"],
    ["минимальный", "minimum"], ["риск", "risk"], ["чужой", "foreign"], ["нагрузке", "load"],
    ["потерь", "losses"], ["длинных", "long"], ["диалогах", "dialogs"], ["платите", "you pay"],
    ["подберём", "pick"], ["точно", "exactly"], ["отметит", "will mark"], ["который", "which"],
    ["выберете", "choose"], ["следующим", "next"], ["шагом", "step"], ["показывать", "show"],
    ["страницы", "pages"], ["популярность", "popularity"], ["новизна", "newness"],
    ["направление", "direction"], ["сортировки", "sorting"], ["предыдущая", "previous"]
  );

  FRAG.push(
    ["думает", "thinking"], ["последнюю", "last"], ["секунду", "second"],
    ["партнёрские", "partner"], ["карты", "cards"], ["сидят", "sit"],
    ["обслуживались", "were served"], ["резидентно", "resident"], ["сообщали", "reported"],
    ["черновиков", "drafts"], ["предложенных", "proposed"], ["текущему", "current"],
    ["последнему", "last"], ["простаивающие", "idle"], ["сохраняют", "keep"],
    ["приглушённо", "muted"], ["прошло", "passed"], ["позиции", "positions"],
    ["черновики", "drafts"], ["посл", "last"], ["используются", "used"],
    ["доступно", "available"], ["занятые", "busy"], ["те", "those"], ["работали", "worked"],
    ["промптов", "prompts"], ["ожидают", "waiting"], ["быстрый", "fast"],
    ["недавних", "recent"], ["вытеснено", "evicted"], ["ради", "for"], ["места", "space"],
    ["восстановление", "recovery"], ["темп", "pace"], ["хост", "host"], ["внутрь", "inside"],
    ["наружу", "outward"], ["удержано", "held"], ["троттлинг", "throttling"],
    ["удерживаются", "held"], ["пробуждение", "wake"], ["восстановлено", "restored"],
    ["был", "was"], ["часть", "part"], ["потеряна", "lost"], ["буфера", "buffer"],
    ["повтор", "retry"], ["интерфейс", "interface"], ["форк", "fork"],
    ["собственного", "own"], ["прокси", "proxy"], ["публикует", "publishes"],
    ["распределение", "distribution"], ["самом", "very"], ["деле", "fact"], ["лежат", "lie"],
    ["закрыть", "close"], ["обошлись", "managed"], ["бы", "would"], ["ценам", "prices"],
    ["долларах", "dollars"], ["сша", "USA"], ["миллион", "million"], ["оставьте", "leave"],
    ["цену", "price"], ["она", "it"], ["считаться", "be counted"], ["входная", "input"],
    ["раз", "once"], ["сброса", "reset"], ["небо", "Sky"], ["зелень", "Green"],
    ["гигабайт", "gigabytes"], ["вообще", "at all"], ["влезло", "fit"], ["включая", "including"],
    ["эмбеддинги", "embeddings"], ["стартовая", "starting"], ["весь", "all"], ["прямо", "right"],
    ["пика", "peak"], ["именно", "exactly"], ["потолок", "ceiling"], ["разбора", "parsing"],
    ["молчит", "silent"], ["выполняющееся", "running"], ["гаснут", "go dark"],
    ["действия", "actions"], ["гаснет", "goes dark"], ["оборвётся", "will break"],
    ["останется", "will stay"], ["месте", "place"], ["потоков", "threads"], ["роутере", "router"],
    ["выгружается", "unloading"], ["прогреваю", "warming"], ["него", "it"],
    ["выгружаем", "unloading"], ["текущую", "current"], ["рядом", "nearby"], ["слой", "layer"],
    ["ставится", "set"], ["активная", "active"], ["необратимо", "irreversibly"],
    ["удалено", "deleted"], ["освобождено", "freed"], ["удаления", "deletion"],
    ["выдаче", "output"], ["репозиториев", "repos"], ["раскройте", "open"],
    ["карточку", "card"], ["увидеть", "see"], ["попробуйте", "try"], ["отключите", "disable"],
    ["черновая", "draft"], ["голова", "head"], ["спекулятивного", "speculative"],
    ["декодирования", "decoding"], ["самостоятельная", "separate"], ["архитектура", "architecture"],
    ["лицензия", "license"], ["доступ", "access"], ["репозитории", "repos"], ["первого", "first"],
    ["отдельно", "separately"], ["качается", "downloads"], ["обновлено", "updated"],
    ["подставить", "insert"], ["суммарно", "total"], ["куда", "where"], ["подпапка", "subfolder"],
    ["вкл", "on"], ["выкл", "off"], ["алиасы", "aliases"], ["авто", "auto"], ["справка", "help"],
    ["изм", "changed"], ["предпросмотра", "preview"], ["работающая", "running"],
    ["прописана", "specified"], ["значениям", "values"], ["перечень", "list"],
    ["пересчитаны", "recomputed"], ["правки", "edits"], ["руками", "manually"],
    ["ваши", "your"], ["подобрать", "pick"], ["уточните", "specify"], ["справке", "help"],
    ["подставлены", "inserted"], ["мастера", "wizard"], ["установки", "setup"],
    ["изменения", "changes"], ["переключиться", "switch"], ["потерять", "lose"], ["их", "their"],
    ["редактируется", "edited"], ["браузере", "browser"], ["он", "it"], ["загружен", "loaded"],
    ["редактор", "editor"], ["возвращено", "restored"], ["изменятся", "will change"],
    ["применятся", "will apply"], ["кроме", "except"], ["общих", "common"],
    ["привязаны", "bound"], ["логи", "logs"], ["обновятся", "will update"], ["всех", "all"],
    ["изменён", "modified"], ["стартовый", "startup"], ["уйдёт", "will leave"],
    ["процессор", "processor"], ["физических", "physical"], ["логических", "logical"],
    ["самая", "largest"], ["большая", "big"], ["минус", "minus"], ["браузер", "browser"],
    ["чужие", "foreign"], ["приложения", "apps"], ["той", "same"], ["же", "same"],
    ["карте", "card"], ["видеокарта", "graphics card"], ["подберёт", "will pick"],
    ["конфигурацию", "configuration"], ["если", "if"], ["сервере", "server"],
    ["основных", "main"], ["конец", "end"], ["разобрано", "parsed"], ["показываем", "showing"],
    ["читаем", "reading"], ["стр", "lines"], ["крупный", "large"], ["влезающий", "fitting"],
    ["выбран", "selected"], ["переопределить", "override"], ["включённые", "enabled"],
    ["нужные", "needed"], ["тиры", "tiers"], ["деталей", "details"], ["качать", "download"],
    ["ручные", "manual"], ["нашёл", "found"], ["деталях", "details"], ["ни", "nor"],
    ["подходит", "fits"], ["появляются", "appear"], ["мере", "measure"],
    ["изображение", "image"], ["ассистент", "assistant"], ["разработчик", "developer"],
    ["символов", "chars"], ["см", "see"], ["этот", "this"], ["предлагал", "suggested"],
    ["инструментов", "tools"], ["ушёл", "went"], ["событиями", "events"], ["единого", "single"],
    ["тела", "body"], ["запишется", "will be written"], ["завершения", "completion"],
    ["появился", "appeared"], ["них", "them"], ["взято", "taken"], ["отправлено", "sent"],
    ["одним", "one"], ["телом", "body"], ["полное", "full"], ["выбери", "choose"],
    ["листают", "scroll"], ["хранится", "stored"], ["перезапуска", "restart"], ["работе", "work"],
    ["выдели", "select"], ["копирования", "copying"],
    /* слова из DOM-скана, которых не было в частотном списке */
    ["запуска", "startup"], ["выгрузки", "offload"], ["оффлоад", "offload"],
    ["потоки", "threads"], ["отладка", "debugging"], ["несколько", "several"],
    ["грузим", "loading"], ["шарды", "shards"], ["маппинга", "mapping"],
    ["обязателен", "required"], ["только", "only"], ["удаляются", "deleted"],
    ["найти", "find"], ["до", "until"], ["найти", "find"], ["искать", "search"],
    ["имени", "name"], ["папке", "folder"], ["диске", "disk"], ["занято", "used"]
  );
  Object.assign(EXACT, {
    "В настройки": "To Settings", "Slate · Мастер настройки": "Slate · Setup wizard",
    "Мастер настройки": "Setup wizard", "Требуется этим сервером": "Required by this server",
    "Содержание запроса": "Request contents", "перемещение · вкладки · копирование": "move · tabs · copy",
    /* мастер /setup: Strata-паки скачиваются, но не настраиваются как llama.cpp */
    "Это Strata-пакет: он запускается провайдером Strata, а мастер настраивает llama.cpp. Скачайте пакет на странице Models.": "This is a Strata pack: the Strata provider runs it, while this wizard configures llama.cpp. Download the pack on the Models page.",
    "Strata-пакет: скачивается на странице Models и запускается провайдером Strata, не llama.cpp": "Strata pack: downloaded on the Models page, run by the Strata provider, not llama.cpp",
    "В репозитории нет GGUF-квантов для llama.cpp — только Strata-паки. Скачайте их на странице Models: такие пакеты запускает провайдер Strata.": "This repository has no GGUF quants for llama.cpp — only Strata packs. Download them on the Models page: the Strata provider runs such packs.",
    "Модель скачивается в папку models; настройки применятся сразу, движок запускайте после завершения загрузки.": "The model is downloading into the models folder; settings apply right away — start the engine after the download finishes."
  });
  FRAG.push(
    ["провайдером", "provider"], ["провайдер", "provider"],
    ["Strata-паки", "Strata packs"], ["Strata-пакет", "Strata pack"],
    ["пакеты", "packs"], ["пакет", "pack"]
  );

  FRAG.push(
    ["с", "with"], ["токены", "tokens"], ["а", "but"], ["гиб", "GiB"], ["один", "one"],
    ["очереди", "queue"], ["поэтому", "so"], ["удалось", "succeeded"], ["каталог", "catalog"],

["страница", "page"], ["через", "via"], ["имя", "name"], ["запросам", "requests"], ["будет", "will be"], ["как", "how"], ["локальных", "local"], ["этом", "this"], ["ттх", "specs"], ["отвечает", "responds"], ["отдаёт", "returns"], ["было", "was"], ["ничего", "nothing"], ["иначе", "otherwise"], ["старте", "start"], ["старта", "start"], ["сбросить", "reset"], ["состояние", "state"], ["файлы", "files"], ["поверх", "on top of"], ["панели", "panel"], ["трогаем", "touch"], ["лог", "log"], ["разбор", "parsing"], ["то", "then"], ["вне", "outside"], ["окно", "window"], ["программе", "program"], ["загруженных", "loaded"], ["странице", "page"], ["опрос", "polling"], ["текст", "text"], ["так", "so"], ["вашу", "your"], ["сразу", "immediately"], ["быть", "be"], ["пачками", "in batches"], ["даже", "even"], ["берём", "take"], ["отдельным", "separate"], ["статистики", "stats"], ["записей", "records"], ["клиент", "client"], ["байты", "bytes"], ["пресета", "preset"], ["попадание", "hits"], ["каждая", "each"], ["ячейка", "cell"], ["байт", "byte"], ["обработки", "processing"], ["новые", "new"], ["нагрузка", "load"], ["соединение", "connection"], ["закрыто", "closed"], ["перезапущен", "restarted"], ["экспертам", "experts"], ["карта", "card"], ["сохранятся", "will be saved"], ["загруженные", "loaded"], ["всё", "everything"], ["обрезано", "truncated"], ["представлении", "view"], ["работающий", "running"], ["текущего", "current"], ["вернуть", "restore"], ["конфиг", "config"], ["ключи", "keys"], ["перерисовки", "redraws"], ["потока", "stream"], ["живой", "live"], ["работы", "work"], ["настроить", "adjust"], ["пустым", "empty"], ["топ", "top"], ["загрузкам", "loads"], ["популярности", "popularity"], ["новизне", "freshness"], ["данных", "data"], ["включите", "enable"], ["целиком", "whole"], ["маленький", "small"], ["относится", "refers"], ["ли", "whether"], ["живого", "live"], ["терракота", "Terracotta"], ["яркий", "bright"], ["оранжевый", "orange"], ["лёд", "Ice"], ["мб", "MB"], ["движку", "engine"], ["статика", "static"], ["счётчики", "counters"], ["тензоров", "tensors"], ["реально", "really"], ["сами", "themselves"], ["данные", "data"], ["короткий", "short"], ["сохраняется", "saved"], ["вида", "look"], ["драфта", "draft"], ["существующий", "existing"], ["живые", "live"], ["программный", "programmatic"], ["тепловой", "thermal"], ["чанкам", "chunks"], ["оценка", "estimate"], ["символа", "char"], ["тексты", "texts"], ["фрейминга", "framing"], ["сырые", "raw"], ["клиенту", "client"], ["отдельный", "separate"], ["оборвался", "broke"], ["серии", "series"], ["наш", "our"], ["порт", "port"], ["та", "that"], ["читается", "read"], ["возвращает", "returns"], ["перезаписывается", "overwritten"], ["либо", "or"], ["явное", "explicit"], ["лучший", "best"], ["эту", "this"], ["ч", "h"]
  );
  FRAG.push(
    ["тёмная", "dark"], ["медленнее", "slower"], ["предупр", "warnings"], ["ожидающих", "waiting"],
    ["лучшее", "best"], ["момента", "moment"], ["линк", "link"], ["показаний", "readings"], ["связь", "connection"], ["сброшены", "reset"], ["сегодняшнего", "today"], ["последним", "last"], ["управление", "control"], ["каждый", "each"], ["рассуждением", "reasoning"], ["остались", "remained"], ["переключателя", "switch"], ["обработчик", "handler"], ["оставлен", "left"], ["случай", "case"], /*B2*/
["вернут", "will return"], ["скачивающиеся", "downloading"], ["которых", "which"], ["среди", "among"], ["удалённый", "deleted"], ["получить", "get"], ["рендер", "render"], ["повторится", "will repeat"], ["таймеру", "timer"], ["этому", "this"], ["серверу", "server"], ["расширенные", "advanced"], ["подобран", "picked"], ["дельты", "deltas"], ["накладываются", "stack"], ["пересчитывают", "recompute"], ["схему", "schema"], ["со", "with"], ["базовому", "base"], ["запросу", "request"], ["валидна", "valid"], ["базы", "base"], ["несовместима", "incompatible"], ["подбором", "fitting"], ["честно", "honestly"], ["выходим", "exit"], ["баннер", "banner"], ["врал", "lied"], ["подборе", "fit"], ["дельта", "delta"], ["правит", "adjusts"], ["скрытые", "hidden"], ["режимы", "modes"], ["события", "events"], ["правок", "edits"], ["фокус", "focus"], ["ряду", "series"], ["дёшево", "cheap"], ["сегмент", "segment"], ["перерисует", "redraws"], ["заглушка", "placeholder"], ["читаемости", "readability"], ["полной", "full"], ["превью", "preview"], ["точки", "points"], ["обновит", "updates"], ["боковой", "side"], ["бэкапом", "backup"], ["записанный", "written"], ["свободное", "free"], ["место", "space"], ["скоростью", "speed"], ["выберите", "select"], ["шаги", "steps"], ["выбора", "selection"], ["раньше", "earlier"], ["открывалась", "opened"], ["появлялся", "appeared"], ["нажатия", "press"], ["теперь", "now"], ["первом", "first"], ["открытии", "open"], ["популярные", "popular"], ["уточняет", "clarifies"], ["догрузка", "loading"], ["описание", "description"], ["справа", "right"], ["две", "two"], ["аккуратные", "neat"], ["подошло", "came"], ["измените", "change"], ["деталь", "detail"], ["знает", "knows"], ["дату", "date"], ["лицензию", "license"], ["прислал", "sent"], ["ищем", "searching"], /*B4*/
["появляется", "appears"], ["бейджи", "badges"], ["заполняются", "fill"], ["готовности", "readiness"], ["критерий", "criterion"], ["серверного", "server"], ["бейджа", "badge"], ["чего", "what"], ["начать", "start"], ["разворачиваются", "open up"], ["аккордеон", "accordion"], ["блоком", "block"], ["внизу", "below"], ["видно", "visible"], ["какой", "which"], ["нужна", "needed"], ["удалённая", "deleted"], ["нечего", "nothing to"], ["удался", "succeeded"], ["сменена", "changed"], ["приходит", "comes"], ["таймер", "timer"], ["обновилась", "updated"], ["открылась", "opened"], ["догрузке", "loading"], ["графов", "graphs"], ["чужая", "foreign"], ["упирается", "is bound"], ["против", "against"], ["интерфейсе", "interface"], ["веб", "web"], ["интерфейса", "interface"], ["лежит", "lies"], ["вместо", "instead"], ["подключен", "connected"], ["слушает", "listens"], /*B5*/
["обратным", "reverse"], ["попутно", "along the way"]
  );
  FRAG.push(
    ["собирая", "collecting"], ["билд", "build"], ["температура", "temperature"], ["частоты", "frequencies"], ["телеметрию", "telemetry"], ["шестиугольная", "hexagonal"], ["размещение", "placement"], ["байтам", "bytes"], ["разделённые", "split"], ["даёт", "gives"], ["доступа", "access"], ["никогда", "never"], ["попадает", "gets"], ["печатать", "print"], ["редкие", "rare"], ["повторные", "repeat"], ["чаще", "more often"], ["раза", "times"], ["забивается", "clogs"], ["заголовка", "header"], ["первые", "first"], ["мегабайты", "megabytes"], ["тензора", "tensor"], ["разница", "difference"], ["выровненных", "aligned"], ["смещений", "offsets"], ["разделённого", "split"], ["продолжают", "continue"], ["смещения", "offsets"], ["следующих", "following"], ["частях", "parts"], ["разделённый", "split"], ["первой", "first"], ["части", "part"], ["частям", "parts"], ["слои", "layers"], ["головы", "head"], ["байта", "bytes"], ["легли", "lie"], ["набивает", "packs"], ["тензорам", "tensors"], ["держит", "holds"], ["измеренного", "measured"], ["помещается", "fits"], ["служебное", "service"], ["плотные", "dense"], ["столько", "so much"], ["сумма", "sum"], ["метка", "label"], ["второго", "second"], ["счётчик", "counter"], ["кандидатов", "candidates"], ["имена", "names"], ["меняются", "change"], ["между", "between"], ["билдами", "builds"], ["разнице", "difference"], ["счётчиков", "counters"], ["мощности", "power"], ["аппаратное", "hardware"], ["замедление", "slowdown"], ["синхронизация", "sync"], ["аппаратный", "hardware"], ["питание", "power"], ["дисплея", "display"], ["платы", "board"], ["политика", "policy"], ["надёжности", "reliability"], ["второй", "second"], ["видеокарты", "graphics card"], ["форме", "form"], ["хвост", "tail"], ["раздача", "distribution"], ["курсором", "cursor"], ["причина", "reason"], ["конца", "end"], ["тогда", "then"], ["стенклоку", "clock"], ["фаза", "phase"], ["незакрытым", "open"], ["потому", "because"], ["обновляет", "updates"], ["завершении", "completion"], ["задачи", "task"], ["героем", "hero"], ["должен", "must"], ["длине", "length"], ["чтения", "reading"], ["приблизительный", "approximate"], ["получила", "got"], ["подумала", "thought"], ["ответила", "replied"], ["совпадает", "matches"], ["читает", "reads"], ["поля", "fields"], ["обрезаются", "trimmed"], ["поле", "field"], ["переживает", "survives"], ["ждёт", "waits"], ["короткое", "short"], ["шапки", "header"], ["там", "there"], ["запомнил", "remembered"], ["шапка", "header"], ["пустела", "emptied"], ["приёмка", "acceptance"], ["позициям", "positions"], ["делим", "split"], ["позицию", "position"], ["снимок", "snapshot"], ["расходуется", "consumed"], ["обёртка", "wrapper"], ["соединением", "connection"], ["блокировка", "locking"], ["просьбе", "request"], ["просим", "asking"], ["точным", "exact"], ["задал", "asked"], ["строке", "line"], ["куску", "chunk"], ["число", "number"], ["дельт", "deltas"], ["приблизительная", "approximate"], ["чанк", "chunk"], ["мы", "we"], ["отдаём", "serve"], ["фрейминг", "framing"], ["тело", "body"], ["видеть", "see"], ["отсюда", "from here"], ["мини", "mini"], ["парсер", "parser"], ["целые", "whole"], ["пришедшего", "arrived"], ["кусками", "in chunks"], ["произвольной", "arbitrary"], ["длины", "length"], ["прямая", "direct"], ["передача", "transfer"], ["разбором", "parsing"], ["отключился", "disconnected"], ["требует", "requires"], ["закрыл", "closed"], ["куска", "chunk"], ["завершение", "completion"], ["стримовый", "streaming"], ["суммарный", "total"], ["локальной", "local"], ["боевой", "production"], ["дерева", "tree"], ["процессов", "processes"], ["проксировать", "proxy"], ["реальный", "real"], ["явному", "explicit"], ["порту", "port"], ["проксирует", "proxies"], ["тестовый", "test"], ["слушающего", "listening"], ["тоже", "also"], ["трогая", "touching"], ["выгружает", "unloads"], ["проекта", "project"], ["проверено", "checked"], ["живом", "live"], ["одна", "one"], ["операция", "operation"], ["эффективные", "effective"], ["сохранённые", "saved"], ["свежее", "freshest"], ["сменить", "change"], ["эффективными", "effective"], ["находится", "is"], ["новой", "new"], ["подстрока", "substring"], ["серия", "series"], ["шард", "shard"], ["суффикса", "suffix"], ["закэшированный", "cached"], ["секции", "section"], ["расходится", "diverges"], ["файлом", "file"], ["перечитаны", "reread"], ["сгенерировать", "generate"], ["секция", "section"], ["профилей", "profiles"], ["одиночного", "single"], ["загруженной", "loaded"], ["старт", "start"], ["пустого", "empty"], ["боевого", "production"], ["флагов", "flags"], ["каждом", "each"], ["сюда", "here"], ["вносить", "make"], ["стартуем", "starting"], ["отличные", "excellent"], ["одиночный", "single"], ["входит", "into"], ["запустился", "started"], ["перезапустился", "restarted"], ["новым", "new"], ["пресетом", "preset"], ["вернул", "returned"], ["сообщил", "reported"], ["логе", "log"], ["дошла", "reached"], ["статуса", "status"], ["трогать", "touch"], ["ключом", "key"], ["поднял", "raised"], ["сна", "sleep"], ["запрещён", "forbidden"], ["такой", "such"], ["конкретной", "specific"], ["обновляют", "update"], ["кладутся", "placed"], ["какие", "which"], ["загружены", "loaded"], ["опасные", "dangerous"], ["требуют", "require"], ["спрашивает", "asks"], ["пользователя", "user"], ["шлёт", "sends"], ["именем", "name"], ["другим", "another"], ["текстом", "text"], ["свободны", "free"], ["поднялся", "came up"], ["неизвестное", "unknown"], ["пусто", "empty"], ["укажите", "specify"], ["размеру", "size"], ["листать", "paging"], ["быстро", "fast"], ["тяжёлый", "heavy"], ["делает", "makes"], ["разобрать", "parse"], ["пачку", "batch"], ["вердикт", "verdict"], ["найдены", "found"], ["лучшим", "best"], ["квантом", "quant"], ["берётся", "taken"], ["считается", "counted"], ["больше", "more"], ["хватает", "enough"], ["запасом", "headroom"], ["тех", "those"], ["влезают", "fit"], ["показывается", "shown"], ["пометкой", "mark"], ["активную", "active"], ["серию", "series"], ["активной", "active"], ["создания", "creation"], ["использование", "usage"], ["СЕРВЕР", "SERVER"], ["ДВИЖОК", "ENGINE"], ["сейчас", "now"], ["последние", "last"], ["шины", "bus"], ["ограничивает", "limits"], ["по", "by"], ["в", "in"], ["к", "to"], ["о", "about"]
  );
  (function () {
    var extra = [];
    FRAG.forEach(function (p) {
      var r = p[0];
      if (/^[а-яё]/.test(r)) extra.push([r.charAt(0).toUpperCase() + r.slice(1),
        p[1].charAt(0).toUpperCase() + p[1].slice(1)]);
    });
    FRAG.push.apply(FRAG, extra);
    FRAG.sort(function (a, b) { return b[0].length - a[0].length; });
  })();

  /* Стем-правила: один стем закрывает все падежные формы слова (помощь страницам схем). */
  var STEMS = [
    ["автозагрузк", "autostart"], ["автоматическ", "automatic"], ["автоподгонк", "auto-fit"], ["авторизац", "authorization"], ["агент", "agent"], ["агрессивн", "aggressive"], ["адаптер", "adapter"], ["адаптац", "adaptation"], ["адаптивн", "adaptive"], ["адрес", "address"], ["активн", "active"], ["актуальн", "relevant"], ["алиас", "alias"], ["альтернатив", "alternative"], ["аналог", "analog"], ["аргумент", "argument"], ["архитектур", "architecture"], ["ассистент", "assistant"], ["базов", "base"], ["баланс", "balance"], ["батаре", "battery"], ["батч", "batch"], ["безразличн", "irrelevant"], ["бенчмарк", "benchmark"], ["берёт", "takes"], ["бесконечн", "infinite"], ["бесплатн", "free"], ["бита", "broken"], ["битов", "bit"], ["биты", "broken"], ["блокиру", "block"], ["блок", "block"], ["более", "more"], ["больш", "big"], ["браузерн", "browser"], ["буфер", "buffer"], ["быва", "happens"], ["быстр", "fast"], ["бэкенд", "backend"], ["важн", "important"], ["вариац", "variation"], ["вариант", "variants"], ["вблизи", "nearby"], ["вдвое", "twice"], ["верен", "correct"], ["вероятн", "probabilistic"], ["вероятность", "probability"], ["вероятностн", "probabilistic"], ["вес", "weight"], ["весам", "weights"], ["весит", "weighs"], ["ветк", "branch"], ["вечер", "evening"], ["видеокарт", "graphics card"], ["включа", "enables"], ["включённом", "enabled"], ["влез", "fits"], ["влия", "affects"], ["внешн", "external"], ["вниман", "attention"], ["внутренн", "internal"], ["внутри", "inside"], ["возвращ", "returns"], ["возможн", "possible"], ["возьм", "will take"], ["воспроизводим", "reproducible"], ["вредит", "hurts"], ["временн", "temporary"], ["всегда", "always"], ["все", "all"], ["пара", "pair"], ["всего", "total"], ["всей", "whole"], ["всем", "all"], ["всплеск", "spike"], ["встречавш", "encountered"], ["встроенн", "built-in"], ["всю", "whole"], ["вход", "input"], ["выбира", "select"], ["выборк", "sample"], ["выбрал", "selected"], ["выбрасыва", "discard"], ["вывод", "output"], ["выгодн", "beneficial"], ["выгружа", "unloads"], ["выделенн", "dedicated"], ["вызов", "call"], ["выигр", "wins"], ["выключа", "disables"], ["выключ", "off"], ["выполн", "perform"], ["высок", "high"], ["выход", "output"], ["вычислен", "computations"], ["гайдлайн", "guideline"], ["генерат", "generation"], ["гибридн", "hybrid"], ["главн", "main"], ["глобальн", "global"], ["гол", "bare"], ["горяч", "hot"], ["грамм", "gram"], ["границ", "boundary"], ["граф", "graph"], ["грузи", "loads"], ["дава", "give"], ["давно", "long ago"], ["дальн", "far"], ["дамп", "dump"], ["данн", "given"], ["дать", "give"], ["дважды", "twice"], ["деградац", "degradation"], ["деградиру", "degrades"], ["декодировани", "decoding"], ["дели", "splits"], ["деля", "split"], ["держа", "holds"], ["детект", "detect"], ["детерминированн", "deterministic"], ["дефолтн", "default"], ["диагностик", "diagnostics"], ["диалог", "dialog"], ["диапазон", "range"], ["динамич", "dynamic"], ["диск", "disk"], ["дифф", "diff"], ["длин", "long"], ["добав", "adding"], ["документац", "documentation"], ["документ", "document"], ["должн", "must"], ["дол", "share"], ["дополн", "additional"], ["допустим", "acceptable"], ["доста", "gets"], ["доступн", "available"], ["драйвер", "driver"], ["дроп", "drop"], ["дух", "spirit"], ["дёрга", "twitch"], ["единиц", "units"], ["единственн", "only"], ["един", "single"], ["ему", "to it"], ["жадн", "greedy"], ["жду", "wait"], ["жертвова", "sacrifice"], ["жизненн", "vital"], ["жёстк", "hard"], ["забива", "clog"], ["зависани", "hang"], ["зависимост", "dependence"], ["зависим", "depends"], ["зависи", "depends"], ["завязан", "bound"], ["зада", "set"], ["задержк", "delay"], ["зажат", "clamped"], ["заканчива", "ends"], ["закрепи", "pin"], ["закрыва", "closes"], ["замедля", "slows"], ["замен", "replaced"], ["заметн", "noticeable"], ["замысл", "intent"], ["запись", "record"], ["запрет", "forbid"], ["запрос", "request"], ["запущен", "running"], ["запят", "comma"], ["заранее", "in advance"], ["зато", "but"], ["значен", "values"], ["игнориру", "ignore"], ["игра", "plays"], ["идентичност", "identity"], ["идёт", "goes"], ["измерен", "measurements"], ["имее", "has"], ["индекс", "index"], ["инициализиру", "initializes"], ["инлайн", "inline"], ["иногда", "sometimes"], ["инструмент", "tool"], ["интервал", "interval"], ["интерполяц", "interpolation"], ["информационн", "informational"], ["искажа", "distorts"], ["исключительн", "exceptionally"], ["использова", "uses"], ["испортил", "broke"], ["истори", "history"], ["исходн", "original"], ["ищутся", "search"], ["кавычк", "quote"], ["кажд", "each"], ["картин", "picture"], ["карт", "card"], ["кастомн", "custom"], ["квантовани", "quantization"], ["классик", "classic"], ["кластер", "cluster"], ["класть", "put"], ["клиент", "client"], ["ключ", "key"], ["кодек", "codec"], ["кодинг", "coding"], ["кодировк", "encoding"], ["кодов", "code"], ["код", "code"], ["коды", "codes"], ["колонк", "column"], ["командн", "command"], ["коммент", "comment"], ["компенсатор", "compensator"], ["компромисс", "compromise"], ["конвейер", "pipeline"], ["конкретн", "specific"], ["контекст", "context"], ["контрол", "control"], ["конфигурац", "configuration"], ["конфликт", "conflict"], ["короче", "shorter"], ["коротк", "short"], ["корректирующ", "corrective"], ["котор", "which"], ["креативн", "creativity"], ["кривизн", "curvature"], ["крупн", "large"], ["кусков", "chunks"], ["кусок", "chunk"], ["кэш", "cache"], ["латентн", "latency"], ["легк", "easily"], ["лежа", "lie"], ["ленив", "lazy"], ["лету", "fly"], ["линейн", "linear"], ["лишн", "extra"], ["логирова", "log"], ["логич", "logical"], ["логит", "logits"], ["лог", "log"], ["локальн", "local"], ["лома", "breaks"], ["лучше", "better"], ["люб", "any"], ["ляже", "will lie"], ["маленьк", "small"], ["мало", "small"], ["маршрутиз", "routing"], ["маскиру", "masks"], ["маск", "mask"], ["массу", "mass"], ["масштабирова", "scaling"], ["масштаб", "scale"], ["машин", "machine"], ["медиа", "media"], ["медленн", "slow"], ["менее", "less"], ["меньш", "smaller"], ["меня", "change"], ["метаданн", "metadata"], ["метк", "labels"], ["метод", "method"], ["метрик", "metrics"], ["механизм", "mechanism"], ["меша", "interferes"], ["микробатч", "micro-batch"], ["мимо", "past"], ["минимальн", "minimum"], ["минимум", "minimum"], ["много", "many"], ["множител", "multiplier"], ["могу", "can"], ["модел", "model"], ["мониторинг", "monitoring"], ["мощн", "powerful"], ["мультимодальн", "multimodal"], ["мысл", "thoughts"], ["мягч", "softer"], ["набор", "set"], ["навсегда", "forever"], ["нагрев", "heating"], ["нагрузк", "load"], ["наименьш", "smallest"], ["найд", "will find"], ["написани", "writing"], ["например", "for example"], ["нас", "us"], ["настройк", "setting"], ["начальн", "initial"], ["начал", "start"], ["начина", "start"], ["наш", "our"], ["небольш", "small"], ["невалидн", "invalid"], ["недопустим", "unacceptable"], ["нежелательн", "undesirable"], ["независим", "independent"], ["незаданн", "unset"], ["незаменим", "irreplaceable"], ["неизвестн", "unknown"], ["немногим", "few"], ["ненулев", "non-zero"], ["непрерывн", "continuous"], ["непуст", "non-empty"], ["неразобранн", "unparsed"], ["нескольк", "several"], ["несовместимост", "incompatibilities"], ["нестандартн", "non-standard"], ["нехватк", "shortage"], ["нечувствительн", "insensitive"], ["низк", "low"], ["ним", "it"], ["нормализац", "normalization"], ["нотац", "notation"], ["ноутбук", "laptop"], ["оба", "both"], ["област", "area"], ["обработанн", "processed"], ["обработк", "processing"], ["обратно", "back"], ["обратн", "reverse"], ["обращени", "address"], ["обраща", "turn"], ["обреза", "trims"], ["обрыв", "breaks"], ["обучающ", "training"], ["обучени", "training"], ["обход", "bypass"], ["общ", "common"], ["объект", "object"], ["объём", "volume"], ["обычн", "usual"], ["обязан", "must"], ["ограничени", "limitation"], ["ограничен", "limited"], ["одинаков", "same"], ["одновременн", "simultaneous"], ["одномодельн", "single-model"], ["одн", "one"], ["ожидалось", "expected"], ["ожидани", "waiting"], ["окна", "windows"], ["около", "near"], ["они", "they"], ["опасн", "dangerous"], ["операц", "operations"], ["описан", "described"], ["определя", "defines"], ["опрос", "polling"], ["оптимум", "optimum"], ["оригинальн", "original"], ["освобожда", "frees"], ["основани", "basis"], ["основн", "main"], ["остальн", "remaining"], ["останавлива", "stops"], ["остаё", "remains"], ["остаю", "remain"], ["осторожно", "carefully"], ["отбира", "pick"], ["ответ", "answer"], ["отдава", "give"], ["отдельн", "separate"], ["откатил", "rolled back"], ["откат", "rollback"], ["отключа", "disables"], ["отключен", "disabled"], ["отключени", "disabling"], ["открыва", "opens"], ["отладк", "debugging"], ["относитесь", "refer"], ["отобража", "displayed"], ["отсечени", "cutting"], ["отсека", "cut"], ["оффлоад", "offload"], ["очища", "cleared"], ["пада", "falls"], ["память", "memory"], ["параллельн", "parallel"], ["парсинг", "parsing"], ["парси", "parses"], ["пачк", "batch"], ["перв", "first"], ["периодич", "periodic"], ["перплекси", "perplexity"], ["пики", "peaks"], ["пинг", "ping"], ["пиша", "write"], ["пише", "is written"], ["перевод", "translation"], ["перегенериру", "regenerates"], ["переданн", "passed"], ["переиспользов", "reuse"], ["переключа", "switches"], ["переключени", "switching"], ["перекро", "will overlap"], ["перекрыва", "overlaps"], ["перен", "carries"], ["переопределени", "override"], ["переполнени", "overflow"], ["переранжировани", "re-ranking"], ["пересборк", "rebuild"], ["перестан", "will stop"], ["перестать", "stop"], ["переупаковк", "repack"], ["переупаковыва", "repack"], ["перечисля", "lists"], ["перечитыва", "rereads"], ["планировщик", "scheduler"], ["план", "plan"], ["плати", "pay"], ["плотн", "dense"], ["плохо", "bad"], ["плюс", "plus"], ["поведен", "behavior"], ["поверхност", "surface"], ["повседневн", "everyday"], ["повтори", "repeat"], ["повторн", "repeated"], ["повтор", "repeat"], ["повышен", "increase"], ["подбира", "fits"], ["подвешива", "suspend"], ["подгонк", "fitting"], ["подгоня", "will fit"], ["поддержива", "supports"], ["подкаталог", "subfolders"], ["поднима", "raises"], ["подниме", "will rise"], ["подозрени", "suspicion"], ["подойд", "will fit"], ["подробност", "details"], ["подставля", "inserts"], ["подталкива", "pushing"], ["подтягива", "pulls"], ["позволя", "allows"], ["пойд", "will go"], ["показыва", "shows"], ["полезн", "useful"], ["полнот", "completeness"], ["полн", "full"], ["положи", "will put"], ["получен", "received"], ["поменя", "change"], ["помечен", "marked"], ["помога", "helps"], ["понимани", "understanding"], ["понимая", "understanding"], ["понима", "understands"], ["попада", "get into"], ["поперёк", "across"], ["поправлен", "fixed"], ["порог", "threshold"], ["порт", "port"], ["порядк", "order"], ["последовательн", "sequence"], ["последн", "last"], ["постоянн", "constant"], ["потер", "losses"], ["потребитель", "consumer"], ["появлени", "appearance"], ["правд", "truth"], ["практик", "practice"], ["предел", "limit"], ["предсказуемост", "predictability"], ["предупрежда", "warns"], ["пресет", "preset"], ["префикс", "prefix"], ["привязк", "binding"], ["применени", "application"], ["применя", "applies"], ["приняти", "acceptance"], ["приоритет", "priority"], ["прирост", "gain"], ["присутстви", "presence"], ["приш", "arrived"], ["приёмк", "acceptance"], ["проблем", "problems"], ["пробуждени", "wake-up"], ["проверк", "checks"], ["проверя", "checks"], ["прогон", "run"], ["продолжа", "continue"], ["продолжени", "continuation"], ["проектор", "projector"], ["проз", "prose"], ["проигрыва", "lose"], ["производительност", "performance"], ["производительн", "performance"], ["произвольн", "arbitrary"], ["промах", "miss"], ["промежуточн", "intermediate"], ["промпт", "prompt"], ["пропорц", "proportion"], ["пропорциональн", "proportional"], ["пропущен", "skipped"], ["просад", "drops"], ["наибольш", "largest"], ["прослушивани", "listening"], ["простаивающ", "idle"], ["просто", "just"], ["прост", "simple"], ["просыпа", "wakes"], ["процесс", "process"], ["прям", "direct"], ["публичн", "public"], ["пулинг", "pooling"], ["пул", "pool"], ["пуст", "empty"], ["пусть", "let"], ["пыта", "try"], ["рабоч", "working"], ["равн", "equal"], ["разбиени", "splitting"], ["разбира", "parses"], ["разда", "serves"], ["разделени", "splitting"], ["разделённ", "split"], ["размерност", "dimensions"], ["разнообраз", "variety"], ["разн", "different"], ["разов", "one-off"], ["разреша", "allows"], ["разрешая", "allowing"], ["разреши", "allow"], ["разрешённ", "allowed"], ["разумн", "reasonable"], ["разы", "times"], ["распределени", "distribution"], ["рассуждени", "reasoning"], ["рассчитана", "calculated"], ["раст", "grows"], ["расширени", "expansion"], ["расширенн", "advanced"], ["расшири", "expand"], ["рва", "tear"], ["репозитори", "repository"], ["регистр", "register"], ["регресси", "regression"], ["редк", "rare"], ["режу", "cut"], ["резервн", "backup"], ["результат", "results"], ["рекомендац", "recommendation"], ["рекомендован", "recommended"], ["рекоменду", "recommended"], ["рестарт", "restarts"], ["реша", "solves"], ["риск", "risks"], ["ровн", "even"], ["рол", "roles"], ["рост", "growth"], ["русск", "Russian"], ["ручн", "manual"], ["рычаг", "lever"], ["сайт", "site"], ["самих", "their"], ["самой", "same"], ["самого", "same"], ["самы", "most"], ["свап", "swap"], ["свети", "shines"], ["свободн", "free"], ["своей", "its"], ["своим", "its"], ["своих", "its"], ["свойств", "properties"], ["свойство", "property"], ["свой", "own"], ["свою", "its"], ["своё", "its"], ["связан", "linked"], ["связк", "bundle"], ["связн", "linked"], ["сдвиг", "shift"], ["секретн", "secret"], ["семья", "family"], ["серверн", "server"], ["сервер", "server"], ["середин", "middle"], ["сесс", "sessions"], ["запреща", "forbid"], ["поряд", "order"], ["сид", "seed"], ["вид", "type"], ["имен", "name"], ["удержива", "holds"], ["эксперим", "experimental"], ["нечувствителен", "insensitive"], ["завися", "depend"], ["полезен", "useful"], ["актуален", "relevant"], ["сигм", "sigma"], ["важен", "important"], ["игнорирова", "ignore"], ["генериру", "generates"], ["диагностич", "diagnostic"], ["используе", "is used"], ["генераци", "generation"], ["жертву", "sacrifice"], ["соединени", "connection"], ["очередь", "queue"], ["жив", "live"], ["конц", "end"], ["включени", "enabling"], ["сетев", "network"], ["разбор", "parsing"], ["пишу", "write"], ["просад", "drops"], ["наибольш", "largest"], ["следи", "watch"], ["созда", "create"], ["отозва", "revoke"], ["отозванн", "revoked"], ["выпуст", "issue"], ["выпущен", "issued"], ["друг", "other"], ["напрямую", "directly"], ["подключ", "connect"], ["перезапуст", "restart"], ["сильне", "stronger"], ["сильно", "strong"], ["сильн", "strong"], ["силён", "strong"], ["синхронн", "synchronous"], ["систем", "system"], ["скача", "will download"], ["скачива", "download"], ["скейлинг", "scaling"], ["скрипт", "scripts"], ["скрывает", "hides"], ["слаб", "weak"], ["слепне", "goes blind"], ["слеш", "slash"], ["слишком", "too"], ["слот", "slot"], ["слоям", "layers"], ["случайност", "randomness"], ["случайн", "random"], ["слуша", "listen"], ["смен", "change"], ["смож", "will be able"], ["смысл", "meaning"], ["снапшот", "snapshots"], ["снижа", "reduces"], ["снима", "removes"], ["совместимост", "compatibility"], ["совместим", "compatible"], ["совпада", "coincide"], ["совпаден", "coincidences"], ["современн", "modern"], ["содержи", "contains"], ["соедини", "connections"], ["создаё", "is created"], ["сокет", "sockets"], ["сокращённ", "abbreviated"], ["сон", "sleep"], ["сообщен", "message"], ["соседств", "adjacent"], ["сосед", "neighbors"], ["сохранени", "saving"], ["сохраня", "save"], ["соочета", "combines"], ["спекулятивн", "speculative"], ["спекуляци", "speculation"], ["спецрежим", "special mode"], ["сплит", "split"], ["способен", "able"], ["способ", "way"], ["справля", "copes"], ["сработа", "will work"], ["средн", "average"], ["среза", "cuts"], ["срезан", "cut"], ["стабилизиру", "stabilize"], ["стабильност", "stability"], ["стабильнее", "more stable"], ["стабильн", "stable"], ["ставя", "put"], ["стандарт", "standard"], ["становит", "becomes"], ["стар", "old"], ["стати", "static"], ["стек", "stack"], ["стои", "costs"], ["страниц", "page"], ["стратеги", "strategy"], ["страху", "insures"], ["стриминг", "streaming"], ["стрим", "stream"], ["строк", "lines"], ["строг", "strict"], ["строи", "is built"], ["стро", "builds"], ["сужа", "narrows"], ["суммарн", "total"], ["сценари", "scenarios"], ["счита", "counts"], ["съеда", "eat up"], ["сэмплер", "sampler"], ["сэмплинг", "sampling"], ["таймаут", "timeout"], ["тайминг", "timings"], ["тег", "tags"], ["текст", "text"], ["теле", "tv"], ["тем", "than"], ["температур", "temperature"], ["тензорн", "tensor"], ["тензор", "tensors"], ["терминал", "terminal"], ["типичн", "typical"], ["тип", "types"], ["тихо", "quiet"], ["токенайзер", "tokenizer"], ["токенизатор", "tokenizer"], ["токенизац", "tokenization"], ["токен", "token"], ["тонк", "thin"], ["тормозя", "slow"], ["точнее", "more precise"], ["точност", "precision"], ["тракту", "interprets"], ["требова", "require"], ["туда", "there"], ["турн", "turns"], ["тут", "here"], ["тюнинг", "tuning"], ["убери", "remove"], ["убира", "removes"], ["убрать", "remove"], ["уверенност", "confidence"], ["увод", "lead away"], ["удаля", "deletes"], ["удалённ", "deleted"], ["удобнее", "more convenient"], ["удобно", "convenient"], ["узк", "narrow"], ["указывае", "is specified"], ["указыва", "specifies"], ["уменьшени", "reduction"], ["упадё", "will fall"], ["управля", "managed"], ["упрё", "will rest"], ["урезани", "trimming"], ["уреза", "trims"], ["усечённ", "truncated"], ["ускорени", "acceleration"], ["ускоритель", "accelerator"], ["ускори", "speed up"], ["ускоря", "speeds up"], ["устаревш", "outdated"], ["устройств", "devices"], ["уходи", "leaves"], ["участву", "participate"], ["учитывае", "is taken into account"], ["учитыва", "take into account"], ["учёт", "accounting"], ["файл", "file"], ["фактор", "factor"], ["факт", "fact"], ["физическ", "physical"], ["фиксированн", "fixed"], ["фиксиру", "fixes"], ["фонов", "background"], ["формат", "format"], ["характер", "character"], ["хвати", "suffice"], ["хвост", "tail"], ["ход", "run"], ["ходи", "runs"], ["ходя", "run"], ["хорош", "good"], ["хост", "host"], ["целев", "target"], ["цел", "whole"], ["цен", "price"], ["цепочк", "chains"], ["цикл", "cycle"], ["частот", "frequency"], ["част", "frequent"], ["чат", "chat"], ["чекпоинт", "checkpoint"], ["чем", "than"], ["чернов", "draft"], ["числ", "number"], ["читаю", "are read"], ["чтени", "reading"], ["чуж", "foreign"], ["шаблон", "template"], ["шапк", "header"], ["шорткат", "shortcut"], ["штрафу", "penalizes"], ["штраф", "penalty"], ["эвристик", "heuristics"], ["экзотик", "exotic"], ["экономит", "saves"], ["эконом", "saving"], ["экспериментальн", "experimental"], ["эксперимент", "experiment"], ["эксперт", "experts"], ["экспонент", "exponent"], ["эмбеддер", "embedder"], ["эмбеддинг", "embeddings"], ["эндпоинт", "endpoints"], ["энтропи", "entropy"], ["эти", "these"], ["эффект", "effect"], ["явно", "explicitly"], ["явн", "explicit"], ["ядер", "cores"], ["ядр", "cores"], ["писа", "write"], ["сочета", "combines"]
  ];
  STEMS.sort(function (a, b) { return b[0].length - a[0].length; });
  var STEM_RE = STEMS.map(function (p) {
    var st = p[0], c0 = st.charAt(0);
    var head = /[а-яё]/.test(c0) ? "[" + c0 + c0.toUpperCase() + "]" + st.slice(1) : st;
    return [new RegExp("(?<![А-Яа-яЁё])" + head + "[а-яё]*", "g"), p[1]];
  });

  FRAG.push(["ТТХ", "Specs"], ["ВНИМАНИЕ", "WARNING"], ["ВАЖНО", "IMPORTANT"], ["API-ключ", "API key"], ["скрыть", "hide"], ["т.п", "etc"], ["т.д", "etc"], ["т. п", "etc"], ["т. д", "etc"]);
  /* подсказка «движок не читает квант»: предложение приходит с сервера */
  FRAG.push(
    ["Модель написана в формате", "The model is quantized as"],
    ["такие файлы читает только движок", "only this engine reads such files:"],
    ["её читает движок", "it is read by engine"],
    ["и он уже установлен — переключите Slate на него в «Компонентах»", "and it is already installed — switch Slate to it in Components"],
    ["В рабочем слоте bin/ его нет — поставьте пин-сборку в «Компонентах», и модель запустится.", "It is not in the bin/ serving slot — install the pinned build in Components and the model will start."],
    ["не поддерживает тип квантования", "does not support the quantization type"],
    ["его читает движок", "it is read by engine"],
    ["поставьте его в «Компонентах»", "install it in Components"]
  );
  var FRAG_RE = FRAG.map(function (p) {
    var ru = p[0], en = p[1];
    var esc = ru.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    var pre = /^[А-Яа-яЁё]/.test(ru) ? "(?<![А-Яа-яЁё])" : "";
    var post = /[А-Яа-яЁё]$/.test(ru) ? "(?![А-Яа-яЁё])" : "";
    return [new RegExp(pre + esc + post, "g"), en];
  });

  var RULES = [
    [/^С (?=\d)/, "Since "],
    [/(?<![А-Яа-яЁё])самoго(?![А-Яа-яЁё])/g, "the"],
    [/(?<![А-Яа-яЁё])бóльшую(?![А-Яа-яЁё])/g, "greater"],
    [/(?<![А-Яа-яЁё])бóльшая(?![А-Яа-яЁё])/g, "greater"],
    [/(\d+(?:[.,]\d+)?)\s*мин(?![А-Яа-яЁё])/g, "$1 min"],
    [/(\d+(?:[.,]\d+)?)\s*с(?![А-Яа-яЁёA-Za-z])/g, "$1 s"],
    [/(\d[\d\s.,]*)\s+из\s+(\d[\d\s.,]*)/g, "$1 of $2"]
  ];

  function trCore(core) {
    if (Object.prototype.hasOwnProperty.call(EXACT, core)) return EXACT[core];
    var out = core;
    RULES.forEach(function (r) { out = out.replace(r[0], r[1]); });
    for (var s = 0; s < STEM_RE.length; s++) out = out.replace(STEM_RE[s][0], STEM_RE[s][1]);
    for (var i = 0; i < FRAG_RE.length; i++) out = out.replace(FRAG_RE[i][0], FRAG_RE[i][1]);
    return out;
  }
  function tr(s) {
    if (!s || !/[А-Яа-яЁё]/.test(s)) return s;
    var m = s.match(/^(\s*)([\s\S]*?)(\s*)$/);
    if (!m || !m[2]) return s;
    return m[1] + trCore(m[2]) + m[3];
  }

  var lang = "en";
  try {
    var saved = localStorage.getItem("slate.lang");
    if (saved === "ru" || saved === "en") lang = saved;
  } catch (e) { /* private mode */ }

  var SKIP_SEL = "script, style, textarea, pre, code, .txt, #langbtn";
  function skipped(node) {
    var el = node.nodeType === 1 ? node : node.parentElement;
    return !!(el && el.closest && el.closest(SKIP_SEL));
  }

  var origText = new WeakMap(), appliedText = new WeakMap();
  var origAttr = new WeakMap(), appliedAttr = new WeakMap();
  var ATTRS = ["title", "placeholder", "aria-label"];

  function handleText(node, force) {
    if (skipped(node)) return;
    var cur = node.data;
    var orig = origText.get(node);
    if (appliedText.get(node) === cur) {
      if (!force || orig == null) return;
      var outF = lang === "en" ? tr(orig) : orig;
      if (outF !== cur) { appliedText.set(node, outF); node.data = outF; }
      return;
    }
    origText.set(node, cur);
    var out = lang === "en" ? tr(cur) : cur;
    appliedText.set(node, out);
    if (out !== cur) node.data = out;
  }

  function handleAttrs(el, force) {
    if (skipped(el)) return;
    var store = origAttr.get(el) || {};
    var app = appliedAttr.get(el) || {};
    ATTRS.forEach(function (a) {
      var cur = el.getAttribute(a);
      if (cur == null) return;
      if (app[a] === cur) {
        if (!force || store[a] == null) return;
        var outF = lang === "en" ? tr(store[a]) : store[a];
        if (outF !== cur) { app[a] = outF; el.setAttribute(a, outF); }
        return;
      }
      store[a] = cur;
      var out = lang === "en" ? tr(cur) : cur;
      app[a] = out;
      if (out !== cur) el.setAttribute(a, out);
    });
    if (el.tagName === "INPUT" && /^(button|submit|reset)$/i.test(el.type || "")) {
      var v = el.value;
      if (v && /[А-Яа-яЁё]/.test(v)) {
        if (app.value === v && !force) { /* ours */ }
        else if (app.value === v && force && store.value != null) {
          var vo = lang === "en" ? tr(store.value) : store.value;
          if (vo !== v) { app.value = vo; el.value = vo; }
        } else {
          store.value = v;
          var vou = lang === "en" ? tr(v) : v;
          app.value = vou;
          if (vou !== v) el.value = vou;
        }
      }
    }
    origAttr.set(el, store); appliedAttr.set(el, app);
  }

  function walk(root, force) {
    if (!root) return;
    if (root.nodeType === 3) { handleText(root, force); return; }
    if (root.nodeType !== 1 && root.nodeType !== 9) return;
    if (root.nodeType === 1) handleAttrs(root, force);   /* TreeWalker корень не обходит */
    var tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    var n;
    var nodes = [];
    while ((n = tw.nextNode())) nodes.push(n);
    nodes.forEach(function (x) {
      if (x.nodeType === 3) handleText(x, force);
      else handleAttrs(x, force);
    });
  }

  function updateBtn() {
    var b = document.getElementById("langbtn");
    if (b) {
      b.textContent = lang === "en" ? "EN" : "RU";
      b.title = lang === "en" ? "Language: EN — click for Russian" : "Язык: RU — нажмите для английского";
      b.setAttribute("aria-label", lang === "en" ? "Switch language to Russian" : "Switch language to English");
    }
  }

  function ensureBtn() {
    var th = document.getElementById("theme");
    if (!th || document.getElementById("langbtn")) { updateBtn(); return; }
    var b = document.createElement("button");
    b.type = "button"; b.className = "theme"; b.id = "langbtn";
    b.addEventListener("click", function () { setLang(lang === "en" ? "ru" : "en"); });
    th.parentNode.insertBefore(b, th.nextSibling);
    updateBtn();
  }

  function setLang(next) {
    lang = next;
    try { localStorage.setItem("slate.lang", next); } catch (e) { /* ignore */ }
    document.documentElement.lang = next;
    ensureBtn(); updateBtn();
    /* короткое затухание прячет каскад перерисовок от поллеров после смены языка */
    document.documentElement.classList.add("lang-fade");
    walk(document, true);   /* title - текстовый узел в <head>, walk его восстановит/переведёт */
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        document.documentElement.classList.remove("lang-fade");
      });
    });
    setTimeout(function () { document.documentElement.classList.remove("lang-fade"); }, 450);
  }

  /* confirm/alert/prompt - не DOM, переводим текст вызова. */
  ["confirm", "alert"].forEach(function (name) {
    var orig = window[name];
    if (typeof orig !== "function") return;
    window[name] = function (msg) {
      return orig.call(window, typeof msg === "string" && lang === "en" ? tr(msg) : msg);
    };
  });
  /* Даты/числа через toLocale* без локали: в EN-режиме форсим en-US (месяцы, разделители). */
  ["toLocaleDateString", "toLocaleString", "toLocaleTimeString"].forEach(function (m) {
    var orig = Date.prototype[m];
    if (typeof orig !== "function") return;
    Date.prototype[m] = function (loc, opt) {
      var noLoc = !loc || (Array.isArray(loc) && !loc.length);
      return orig.call(this, (lang === "en" && noLoc) ? "en-US" : loc, opt);
    };
  });

  if (typeof window.prompt === "function") {
    var _prompt = window.prompt.bind(window);
    window.prompt = function (msg, def) {
      return _prompt(typeof msg === "string" && lang === "en" ? tr(msg) : msg, def);
    };
  }

  function init() {
    document.documentElement.lang = lang;
    ensureBtn();
    walk(document, false);
    var obs = new MutationObserver(function (muts) {
      muts.forEach(function (m) {
        if (m.type === "characterData") handleText(m.target, false);
        else if (m.type === "attributes") {
          if (m.target.nodeType === 1) handleAttrs(m.target, false);
          if (m.target.id === "theme") ensureBtn();
        } else if (m.type === "childList") {
          Array.prototype.forEach.call(m.addedNodes, function (nd) { walk(nd, false); });
          if (!document.getElementById("langbtn")) ensureBtn();
        }
      });
    });
    obs.observe(document.documentElement, {
      subtree: true, childList: true, characterData: true,
      attributes: true, attributeFilter: ATTRS.concat(["value"])
    });
  }

  window.SlateI18n = {
    t: tr,
    lang: function () { return lang; },
    set: setLang
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
