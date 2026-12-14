#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slate_settings.py - схема флагов llama-server для раздела Settings в Slate.

Один источник правды для страницы настроек: группы параметров, типы контролов,
справки (RU), значения по умолчанию у самого движка, пресеты, парсинг текущего
запуска (командная строка процесса и start-engine.bat), генерация команды и .bat,
проверки и применение с бэкапом и диффом.

Модель значений: значение параметра - строка (для bool-пар 'on'/'off', для
флага-только bool 'on'), пустая строка = «не задавать, пусть движок возьмёт
своё». Так страница никогда не фиксирует лишнего: в команду попадает только то,
что пользователь явно выбрал, а llama.cpp применяет свои дефолты ко всему
остальному (и перечисляет их в --help).
"""

import difflib
import json
import os
import re
import time

import slate_platform

# kind: B2 - пара --flag/--no-flag; B1 - только --flag;
#       I/F - число; T - свободный текст; S - select со списком opts
_FIELDS = ("id", "flag", "label", "kind", "dflt", "help")


def P(*a, **kw):
    d = dict(zip(_FIELDS, a))
    d.update(kw)
    return d


GROUPS = [
    {"id": "model", "title": "Модель и загрузка", "desc":
     "Что грузим и как: локальный GGUF, репозиторий Hugging Face, шарды, мультимодальный проектор, режим маппинга файла.",
     "params": [
        P("model", "--model", "Путь к GGUF", "T", "обязателен без --hf-repo",
          "Путь к файлу модели. Для разделённых GGUF указывается первый шард "
          "(…-00001-of-00002.gguf) - остальные движок найдёт сам по имени. "
          "Перезапуск обязателен: модель загружается один раз при старте.", aliases=["-m"], env="LLAMA_ARG_MODEL"),
        P("hf_repo", "--hf-repo", "Модель с Hugging Face", "T", "unused",
          "Репозиторий вида user/model:QUANT - движок сам скачает GGUF в кэш "
          "Hugging Face при старте. Квант нечувствителен к регистру, по "
          "умолчанию Q4_K_M. Удобно для разовых моделей без ручной загрузки "
          "файлов. mmproj подтягивается автоматически (отключается --no-mmproj).",
          aliases=["-hf", "-hfr"], env="LLAMA_ARG_HF_REPO"),
        P("hf_file", "--hf-file", "Файл в репозитории HF", "T", "unused",
          "Конкретный файл внутри --hf-repo; перекрывает квант из суффикса "
          "репозитория. Нужен, когда имя файла не совпадает со шаблоном "
          "кванта (например, сплит с нестандартным именем).",
          aliases=["-hff"], env="LLAMA_ARG_HF_FILE"),
        P("alias", "--alias", "Имя модели в API", "T", "имя файла",
          "Алиас, под которым модель видна клиентам (/v1/models). OpenCode и "
          "скрипты обращаются к модели по этому имени. Пусто = имя из файла "
          "модели; менять осторожно - на это имя завязаны клиенты.", aliases=["-a"], env="LLAMA_ARG_ALIAS"),
        P("mmproj", "--mmproj", "Мультимодальный проектор", "T", "unused",
          "Файл mmproj-…gguf для vision-моделей (картинки на входе). Для "
          "текстовых моделей не нужен. При --hf-repo скачивается сам, если "
          "есть в репозитории.", aliases=["-mm"], env="LLAMA_ARG_MMPROJ"),
        P("mmproj_auto", "--mmproj-auto", "mmproj автоматически", "B2", "true",
          "Скачивать ли mmproj-проектор сам при загрузке с Hugging Face. "
          "Выключение (--no-mmproj-auto) экономит трафик на текстовых моделях.",
          neg="--no-mmproj-auto", aliases=["-no-mmproj"]),
        P("load_mode", "--load-mode", "Режим загрузки файла", "S", "auto",
          "auto: mmap, если устройство поддерживает. none: без спецрежима (рекомендован "
          "при override-tensor на CPU). mmap: файл отображается в память, страницы "
          "читаются с диска по требованию - быстрый старт, экономия RAM. mlock: держать "
          "в RAM без свапа (на этой машине нежелательно при MoE-оффлоаде). "
          "dio: DirectIO, где поддерживается.",
          opts=["auto", "none", "mmap", "mlock", "mmap+mlock", "dio"], aliases=["-lm"], env="LLAMA_ARG_LOAD_MODE"),
        P("lazy_mode", "--lazy-mode", "Ленивые тензоры", "S", "auto",
          "on: строки крупных тензоров (например, per-layer embeddings) читаются "
          "с диска по требованию, резидентно не держатся. Нужно mmap. auto включает "
          "только для тензоров > 4 GiB. Первый запрос после пробуждения тогда медленнее.",
          opts=["auto", "on", "off"], aliases=["-lzm"], env="LLAMA_ARG_LAZY_MODE"),
        P("override_tensor", "--override-tensor", "Переопределение тензоров", "T", "unused",
          "pattern=buffer,... - куда класть тензоры по маске имени, например "
          "blk\\.\\d+\\.ffn_exps=CPU для всех экспертов на CPU. Мощный инструмент, "
          "но имена тензоров зависят от архитектуры GGUF - битая маска тихо не сработает.",
          aliases=["-ot"], env="LLAMA_ARG_OVERRIDE_TENSOR", adv=1),
        P("override_kv", "--override-kv", "Переопределение метаданных GGUF", "T", "unused",
          "KEY=TYPE:VALUE - поменять метаданные модели на лету (int/float/bool/str). "
          "Например, выключить BOS/EOS у токенизатора. Опасно: модель может перестать "
          "совпадать со своим чат-шаблоном.", env="LLAMA_ARG_OVERRIDE_KV", adv=1),
        P("lora", "--lora", "LoRA-адаптеры", "T", "unused",
          "Пути к LoRA-адаптерам через запятую. Адаптер должен совпадать с базовой "
          "моделью по архитектуре и размерностям.", env="LLAMA_ARG_LORA", adv=1),
        P("check_tensors", "--check-tensors", "Проверять тензоры при загрузке", "B1", "false",
          "Проверяет данные тензоров на невалидные значения (NaN и т.п.) при "
          "загрузке. Замедляет старт; полезен при подозрении на битый GGUF.",
          env="LLAMA_ARG_CHECK_TENSORS", adv=1),
        P("model_url", "--model-url", "Модель по URL", "T", "unused",
          "Скачать модель по прямому URL при старте (альтернатива локальному пути и HF). "
          "URL должен отдавать именно GGUF-файл.", aliases=["-mu"], env="LLAMA_ARG_MODEL_URL", adv=1),
        P("shard", "--shard", "Дополнительные шарды GGUF", "T", "unused",
          "Extra GGUF-шарды через запятую (алиас --ple): части модели могут лежать "
          "на разных дисках. Обычно не нужен - шарды ищутся рядом с первым файлом.",
          aliases=["--ple"], env="LLAMA_ARG_SHARD", adv=1),
        P("lora_scaled", "--lora-scaled", "LoRA с масштабом", "T", "unused",
          "LoRA-адаптеры с ручным масштабом FNAME:SCALE через запятую - когда "
          "дефолтный вес адаптера слишком силён/слаб.", env="LLAMA_ARG_LORA_SCALED", adv=1),
        P("mmproj_url", "--mmproj-url", "mmproj по URL", "T", "unused",
          "Скачать мультимодальный проектор по URL вместо локального --mmproj.",
          aliases=["-mmu"], env="LLAMA_ARG_MMPROJ_URL", adv=1),
     ]},
    {"id": "ctx", "title": "Контекст и KV-кэш", "desc":
     "Размер контекста, число слотов, типы и поведение KV-кэша, промпт-кэш. "
     "Это главный потребитель VRAM после самих весов: с ростом контекста кэш растёт линейно.",
     "params": [
        P("ctx_size", "--ctx-size", "Размер контекста, токенов", "I", "0 = из модели",
          "Общий размер контекста на слот. 0 берёт значение из метаданных модели. "
          "Больше контекст = больше KV-кэш (при q8_0 на 32768 наша модель занимает "
          "~1.5 ГиБ VRAM). Длинные сессии с агентским чатом легко съедают 16-32k.",
          aliases=["-c"], env="LLAMA_ARG_CTX_SIZE", min=512, step=1024, unit="tok"),
        P("parallel", "--parallel", "Параллельных слотов", "I", "-1 = auto",
          "Число одновременных запросов (слотов). У нас 1: один агент "
          "за раз, зато весь KV-кэш достаётся ему одному. Несколько слотов делят "
          "контекст и VRAM; при --kv-unified кэш общий на всех.",
          aliases=["-np"], env="LLAMA_ARG_N_PARALLEL", min=1, max=64),
        P("kv_unified", "--kv-unified", "Единый KV-кэш слотов", "B2", "on при auto-слотах",
          "Один общий буфер KV на все последовательности вместо буфера на слот. "
          "Экономит память при нескольких слотах и позволяет слотам переиспользовать "
          "общий префикс. При 1 слоте почти безразлично.",
          neg="--no-kv-unified", aliases=["-kvu", "-no-kvu"], env="LLAMA_ARG_KV_UNIFIED", adv=1),
        P("cache_type_k", "--cache-type-k", "Тип KV-кэша (ключи)", "S", "f16",
          "Квантование кэша ключей. q8_0 почти вдвое меньше f16 почти без потери "
          "качества и у нас - стандарт. q4_* ещё меньше, но с заметной деградацией "
          "на длинных контекстах.",
          opts=["f32", "f16", "bf16", "f8_e4m3", "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1"],
          aliases=["-ctk"], env="LLAMA_ARG_CACHE_TYPE_K"),
        P("cache_type_v", "--cache-type-v", "Тип KV-кэша (значения)", "S", "f16",
          "Квантование кэша значений. Рекомендации те же, что у ключей; обычно "
          "типы K и V ставят одинаковыми.", opts=["f32", "f16", "bf16", "f8_e4m3", "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1"],
          aliases=["-ctv"], env="LLAMA_ARG_CACHE_TYPE_V"),
        P("cache_prompt", "--cache-prompt", "Кэширование промптов", "B2", "true",
          "Повторное использование уже обработанного префикса диалога (prefix cache). "
          "Для агентских сессий это главный ускоритель: каждый следующий запрос "
          "не перечитывает всю историю. Выключать не стоит почти никогда.",
          neg="--no-cache-prompt", env="LLAMA_ARG_CACHE_PROMPT"),
        P("cache_reuse", "--cache-reuse", "Мин. чанк переиспользования KV", "I", "0",
          "Минимальный кусок токенов, который пытаемся переиспользовать сдвигом KV "
          "(нужен cache-prompt). 0 отключает этот механизм. Повышение может ускорить "
          "средние диалоги ценой точности совпадения кэша.", env="LLAMA_ARG_CACHE_REUSE", adv=1),
        P("batch_size", "--batch-size", "Логический батч", "I", "2048",
          "Логический максимум токенов в батче обработки. Большие значения ускоряют "
          "prefill, но требуют больше временной памяти и могут давать всплески VRAM.",
          aliases=["-b"], env="LLAMA_ARG_BATCH", adv=1),
        P("ubatch_size", "--ubatch-size", "Физический батч (ubatch)", "I", "512",
          "Физический размер микробатча в задачах графа. Уменьшение срезает пики "
          "VRAM ценой скорости prefill - полезный рычаг при OOM на длинных промптах.",
          aliases=["-ub"], env="LLAMA_ARG_UBATCH"),
        P("cont_batching", "--cont-batching", "Непрерывный батчинг", "B2", "true",
          "Динамическое добавление запросов в батч без ожидания конца текущего. "
          "При одном слоте не играет роли; актуален при параллельных клиентах.",
          neg="--no-cont-batching", aliases=["-cb", "-nocb"], env="LLAMA_ARG_CONT_BATCHING", adv=1),
        P("swa_full", "--swa-full", "Полный SWA-кэш", "B1", "false",
          "Sliding-window модели: держать полный кэш вместо усечённого окна. "
          "Качество на длинных текстах выше, память больше. Нужно немногим архитектурам.",
          env="LLAMA_ARG_SWA_FULL", adv=1),
        P("context_shift", "--context-shift", "Сдвиг контекста (бесконечный текст)", "B2", "false",
          "При переполнении контекста выбрасывать середину и продолжать генерацию "
          "вместо ошибки. Для серверного режима обычно не нужен: клиент сам обрезает историю.",
          neg="--no-context-shift", env="LLAMA_ARG_CONTEXT_SHIFT", adv=1),
        P("kv_unified_per_slot", "--kv-unified-per-slot", "Контекст на слот (общий пул)", "I", "unset",
          "Лимит контекста на каждый слот при общем KV-пуле. Без -c размер пула "
          "становится n_parallel × N. Имеет смысл только вместе с --kv-unified и "
          "несколькими слотами.", env="LLAMA_ARG_KV_UNIFIED_PER_SLOT", adv=1, min=256),
        P("cache_ram", "--cache-ram", "RAM-кэш промптов, MiB", "I", "8192",
          "Макс. размер RAM-кэша промптов (сохранённые KV слотов). -1 без лимита, "
          "0 выключен (для decision-моделей дефолт 0). На 32 ГиБ RAM кэш 8 ГиБ - "
          "разумный стандарт для агентных сессий.", aliases=["-cram"], env="LLAMA_ARG_CACHE_RAM", adv=1, min=-1),
        P("ctx_checkpoints", "--ctx-checkpoints", "Чекпоинты контекста на слот", "I", "32",
          "Сколько снапшотов контекста держать на слот для быстрого отката/переиспользования "
          "префикса. Больше чекпоинтов - быстрее переключение между диалогами, больше RAM.",
          aliases=["-ctxcp", "--swa-checkpoints"], env="LLAMA_ARG_CTX_CHECKPOINTS", adv=1, min=0),
        P("checkpoint_min_step", "--checkpoint-min-step", "Мин. шаг чекпоинтов, токенов", "I", "8192",
          "Минимальный прирост контекста между чекпоинтами. 0 - без минимума (чекпоинт "
          "на каждый запрос).", aliases=["-cms"], env="LLAMA_ARG_CHECKPOINT_MIN_SPACING_NT", adv=1, min=0),
        P("cache_idle_slots", "--cache-idle-slots", "Кэшировать простаивающие слоты", "B2", "true",
          "Сохранять KV простаивающих слотов в prompt-cache при новой задаче (требует "
          "--cache-ram). С unified KV простаивающие слоты при этом очищаются.", neg="--no-cache-idle-slots",
          env="LLAMA_ARG_CACHE_IDLE_SLOTS", adv=1),
        P("keep", "--keep", "Сохранять токенов от начала", "I", "0",
          "Сколько первых токенов контекста не выбрасывать при переполнении (вместе с "
          "--context-shift). -1 = весь начальный промпт.", env="LLAMA_ARG_KEEP", adv=1, min=-1),
        P("rope_scaling", "--rope-scaling", "RoPE-скейлинг", "S", "linear (из модели)",
          "Метод масштабирования RoPE при выходе за обучающий контекст: linear или yarn. "
          "По умолчанию берётся из метаданных модели - трогать только для экспериментов "
          "с длинным контекстом.", opts=["none", "linear", "yarn"], env="LLAMA_ARG_ROPE_SCALING_TYPE", adv=1),
        P("rope_scale", "--rope-scale", "RoPE scale (расширение ×N)", "F", "1.0",
          "Во сколько раз расширить контекст через RoPE scale. Значения >1 без YaRN "
          "обычно деградируют дальний контекст.", env="LLAMA_ARG_ROPE_SCALE", adv=1, min=0.1),
        P("rope_freq_base", "--rope-freq-base", "RoPE: базовая частота", "F", "из модели",
          "Базовая частота NTK-aware скейлинга. Дефолт из модели верен почти всегда.",
          env="LLAMA_ARG_ROPE_FREQ_BASE", adv=1),
        P("rope_freq_scale", "--rope-freq-scale", "RoPE: масштаб частоты (1/N)", "F", "из модели",
          "Множитель частоты (обратный rope-scale). Пара к --rope-freq-base.",
          env="LLAMA_ARG_ROPE_FREQ_SCALE", adv=1),
        P("yarn_orig_ctx", "--yarn-orig-ctx", "YaRN: исходный контекст", "I", "0 = из модели",
          "Оригинальный (обучающий) размер контекста для YaRN-интерполяции.",
          env="LLAMA_ARG_YARN_ORIG_CTX", adv=1),
        P("yarn_ext_factor", "--yarn-ext-factor", "YaRN: фактор расширения (ext)", "F", "-1.0",
          "Доля расширенных RoPE-измерений в YaRN; 0 = полная интерполяция. -1 = авто из модели.",
          env="LLAMA_ARG_YARN_EXT_FACTOR", adv=1),
        P("yarn_attn_factor", "--yarn-attn-factor", "YaRN: фактор внимания (attn)", "F", "-1.0",
          "Масштаб внимания sqrt(t) в YaRN-скейлинге; -1 = авто (sqrt(1+ln(factor))).",
          env="LLAMA_ARG_YARN_ATTN_FACTOR", adv=1),
        P("yarn_beta_slow", "--yarn-beta-slow", "YaRN: beta (медленная)", "F", "-1.0",
          "Корректирующий параметр YaRN для медленных частот; -1 = авто из модели.",
          env="LLAMA_ARG_YARN_BETA_SLOW", adv=1),
        P("yarn_beta_fast", "--yarn-beta-fast", "YaRN: beta (быстрая)", "F", "-1.0",
          "Корректирующий параметр YaRN для быстрых частот; -1 = авто из модели.",
          env="LLAMA_ARG_YARN_BETA_FAST", adv=1),
     ]},
    {"id": "gpu", "title": "GPU, оффлоад и память", "desc":
     "Сколько слоёв и экспертов живёт в VRAM, fit-подгонка под объём карты, Flash Attention. "
     "На этой машине (8 ГиБ VRAM, модель весит ~27 ГиБ) именно эта секция решает скорость decode.",
     "params": [
        P("ngl", "--n-gpu-layers", "Слоёв на GPU", "T", "auto",
          "Сколько слоёв выгрузить на GPU: число, auto или all (99 на практике = все). "
          "У MoE-моделей слои - это в основном attention и dense-части; эксперты "
          "управляются отдельно (--cpu-moe/--n-cpu-moe). Слишком много слоёв при малой "
          "VRAM будет срезано fit-логикой или упадёт по OOM.", aliases=["-ngl", "--gpu-layers"], env="LLAMA_ARG_N_GPU_LAYERS"),
        P("cpu_moe", "--cpu-moe", "Все эксперты MoE на CPU", "B1", "false",
          "Весь MoE-вес остаётся в RAM, GPU считает только dense-слои. Сильно срезает "
          "VRAM, но каждый токен платит чтением экспертов по PCIe - на этой машине "
          "decode падает в разы, если не помогать кэшем экспертов.",
          aliases=["-cmoe"], env="LLAMA_ARG_CPU_MOE"),
        P("n_cpu_moe", "--n-cpu-moe", "Слоёв с экспертами на CPU", "I", "0",
          "Первые N слоёв MoE держать на CPU (остальные - на GPU и в кэше). Тонкая "
          "настройка баланса: у нас 40, остальные слои GPU считает из кэша/памяти.",
          aliases=["-ncmoe"], env="LLAMA_ARG_N_CPU_MOE", min=0),
        P("moe_cache_mib", "--moe-cache-mib", "Кэш экспертов CPU→GPU, MiB", "I", "0 = выключен",
          "Сколько горячих экспертов держать в GPU-кэше (мимо весов слоёв). Главный "
          "компенсатор PCIe-узкого места у MoE на слабом GPU: при 1024 MiB hit кэша "
          "поднимает decode заметно. Больше кэш - меньше запас под KV/графы.",
          env="LLAMA_ARG_MOE_CACHE_MIB", min=0, step=256, unit="MiB"),
        P("moe_cache_cpu_share", "--moe-cache-cpu-share", "Доля CPU-вычислений при промахе кэша", "F", "0.00",
          "При промахе кэша экспертов: доля работы, которую CPU делает из хостовых "
          "экспертов вместо загрузки их на GPU. 0..1. Ненулевые значения могут "
          "выигрывать при узкой шине, но проигрывать при быстрой шине.",
          env="LLAMA_ARG_MOE_CACHE_CPU_SHARE", adv=1, min=0, max=1, step=0.05),
        P("n_cpu_ffn", "--n-cpu-ffn", "Dense FFN слоёв на CPU", "I", "0",
          "Для плотных (не-MoE) моделей: первые N слоёв FFN на CPU. Аналог "
          "--n-cpu-moe для dense-архитектур.", aliases=["-ncffn"], env="LLAMA_ARG_N_CPU_FFN", adv=1, min=0),
        P("kv_offload", "--kv-offload", "KV-кэш на GPU", "B2", "true",
          "Держать ли KV-кэш на GPU. Выключение переносит кэш в RAM: освобождает "
          "VRAM ценой скорости (каждый токен читает кэш). При нехватке VRAM на "
          "длинном контексте - рабочий компромисс вместе с q8_0.",
          neg="--no-kv-offload", aliases=["-kvo", "-nkvo"], env="LLAMA_ARG_KV_OFFLOAD"),
        P("op_offload", "--op-offload", "Операции хоста на GPU", "B2", "true",
          "Выгружать ли тензорные операции хоста на устройство (op-offload). "
          "Выключение освобождает VRAM ценой CPU-нагрузки.",
          neg="--no-op-offload", env="LLAMA_ARG_OP_OFFLOAD", adv=1),
        P("repack", "--repack", "Переупаковка весов", "B2", "true",
          "Переупаковывать ли веса при загрузке в более быстрые для GPU форматы. "
          "Обычно включать.", neg="--no-repack", aliases=["-nr"], env="LLAMA_ARG_REPACK", adv=1),
        P("flash_attn", "--flash-attn", "Flash Attention", "S", "auto",
          "On: внимание считается flash-ядрами - быстрее и меньше памяти на длинных "
          "контекстах, почти всегда выигрыш на CUDA. Off имеет смысл только для "
          "диагностики несовместимостей конкретной карты/драйвера.",
          opts=["auto", "on", "off"], aliases=["-fa"], env="LLAMA_ARG_FLASH_ATTN"),
        P("fit", "--fit", "Автоподгонка под VRAM", "S", "on",
          "Подгонять незаданные аргументы (слои, контекст), чтобы влезть в память "
          "устройств. On страхует от OOM ценой возможного урезания контекста ниже "
          "В нашей связке off: слои (-ngl) задаёт план по свободной VRAM, а при явном -ngl "
           "движок подгонку всё равно не выполняет (в логе: abort).", opts=["on", "off"], env="LLAMA_ARG_FIT"),
        P("fit_target", "--fit-target", "Запас VRAM для fit, MiB", "T", "1024",
          "Целевой запас свободной памяти на каждое устройство при автоподгонке, "
          "MiB через запятую по устройствам. У нас решает, сколько места останется "
          "под пересборку CUDA-графов и чужие приложения на той же карте.",
          aliases=["-fitt"], env="LLAMA_ARG_FIT_TARGET", adv=1),
        P("fit_ctx", "--fit-ctx", "Мин. контекст для fit", "I", "4096",
          "Ниже этого размера fit контекст не урезает. Маленькие значения позволяют "
          "fit жертвовать контекстом ради запуска; большие - запрещают.", aliases=["-fitc"], env="LLAMA_ARG_FIT_CTX", adv=1),
        P("split_mode", "--split-mode", "Режим разбиения по GPU", "S", "layer",
          "layer: слои и KV режутся по картам конвейером (стандарт). row/tensor: "
          "режут веса поперёк - для плотных моделей на нескольких GPU. none: только "
          "главная карта. На одной карте значения не играют роли.",
          opts=["none", "layer", "row", "tensor"], aliases=["-sm"], env="LLAMA_ARG_SPLIT_MODE", adv=1),
        P("main_gpu", "--main-gpu", "Главная GPU", "I", "0",
          "Индекс главной карты (при split-mode none - единственной рабочей; при "
          "row - для промежуточных результатов и KV).", aliases=["-mg"], env="LLAMA_ARG_MAIN_GPU", adv=1, min=0),
        P("device", "--device", "Устройства оффлоада", "T", "все доступные",
          "Список устройств через запятую (none = оффлоад выключен). Полезно, когда "
          "в системе есть встроенная графика, которую llama.cpp не должна трогать.",
          aliases=["-dev"], env="LLAMA_ARG_DEVICE", adv=1),
        P("tensor_split", "--tensor-split", "Доли тензоров по GPU", "T", "равные",
          "Пропорции разбиения весов между картами через запятую (например, 3,1). "
          "Смысл есть только при нескольких GPU и split-mode row/tensor.",
          aliases=["-ts"], env="LLAMA_ARG_TENSOR_SPLIT", adv=1),
        P("rpc", "--rpc", "RPC-серверы (host:port)", "T", "unused",
          "Удалённые бэкенды генерации через запятую. Экзотика для кластеров; "
          "на одном ноутбуке не нужен.", env="LLAMA_ARG_RPC", adv=1),
        P("no_host", "--no-host", "Без host-буфера", "B1", "false",
          "Обходить host-буфер, разрешая дополнительные буферы. Флаг совместимости "
          "для редких конфигураций устройств.", env="LLAMA_ARG_NO_HOST", adv=1),
     ]},
    {"id": "cpu", "title": "CPU-потоки", "desc":
     "Потоки генерации и батча, приоритеты, опрос (poll). На гибридных CPU (P/E-ядра) "
     "иногда выигрывает ручная маска ядер, но по умолчанию движок справляется сам.",
     "params": [
        P("threads", "--threads", "Потоков генерации", "I", "-1 = auto по ядрам",
          "Число CPU-потоков на генерацию токена. -1: движок сам по числу "
          "производительных ядер. На CPU-offload сценариях (эксперты в RAM) это "
          "прямой рычаг скорости decode.", aliases=["-t"], env="LLAMA_ARG_THREADS", min=-1),
        P("threads_batch", "--threads-batch", "Потоков батча/prefill", "I", "как --threads",
          "Потоки на обработку батчей и чтение промпта. Иногда выгодно больше, "
          "чем на генерации (prefill лучше масштабируется).",
          aliases=["-tb"], env="LLAMA_ARG_THREADS_BATCH", adv=1),
        P("prio", "--prio", "Приоритет процессов/потоков", "I", "0",
          "0 normal, 1 medium, 2 high, 3 realtime. Высокие значения могут дать "
          "стабильность под нагрузкой, но realtime способен подвешивать систему - "
          "на ноутбуке не рекомендуется.", env="LLAMA_ARG_PRIO", adv=1, min=-1, max=3),
        P("poll", "--poll", "Уровень опроса (polling)", "I", "50",
          "0 - без опроса (сон), 100 - постоянная проверка готовности работы. "
          "Высокий poll снижает латентность токена ценой батареи и нагрева.",
          env="LLAMA_ARG_POLL", adv=1, min=0, max=100),
        P("cpu_mask", "--cpu-mask", "Маска ядер генерации (hex)", "T", '""',
          "Битовая маска CPU для генерации (произвольная длина hex). На гибридных "
          "P/E-ядрах помогает закрепить генерацию за производительными ядрами.",
          aliases=["-C"], env="LLAMA_ARG_CPU_MASK", adv=1),
        P("cpu_range", "--cpu-range", "Диапазон ядер генерации", "T", "unused",
          "Диапазон lo-hi ядер для генерации; дополняет --cpu-mask.",
          aliases=["-Cr"], env="LLAMA_ARG_CPU_RANGE", adv=1),
        P("cpu_strict", "--cpu-strict", "Строгая привязка к ядрам", "S", "0",
          "Запрещать планировщику уводить потоки с заданной маски/диапазона ядер. "
          "Строгий режим может мешать системе при фоновой нагрузке.", opts=["0", "1"],
          env="LLAMA_ARG_CPU_STRICT", adv=1),
        P("cpu_mask_batch", "--cpu-mask-batch", "Маска ядер батча (hex)", "T", "как --cpu-mask",
          "Отдельная маска для потоков батча/prefill.", aliases=["-Cb"], env="LLAMA_ARG_CPU_MASK_BATCH", adv=1),
        P("threads_batch_prio", "--prio-batch", "Приоритет потоков батча", "I", "0",
          "Как --prio, но для батч-потоков: 0 normal … 3 realtime.",
          env="LLAMA_ARG_PRIO_BATCH", adv=1, min=-1, max=3),
        P("poll_batch", "--poll-batch", "Poll батч-потоков", "I", "50",
          "Уровень опроса для батч-потоков (как --poll, отдельно для prefill).",
          env="LLAMA_ARG_POLL_BATCH", adv=1, min=0, max=100),
        P("numa", "--numa", "NUMA-стратегия", "S", "unused",
          "distribute/isolate/numactl - для NUMA-систем и серверов. На ноутбуке не применяется.",
          opts=["distribute", "isolate", "numactl"], env="LLAMA_ARG_NUMA", adv=1),
     ]},
    {"id": "sampling", "title": "Сэмплинг по умолчанию", "desc":
     "Значения по умолчанию для запросов, которые пришли без своих sampling-параметров. "
     "Важно: клиент (OpenCode, скрипты) обычно задаёт temp/top-p сам в теле запроса - "
     "тогда эти серверные дефолты не применяются. Менять здесь имеет смысл для «голых» "
     "вызовов /completion и чата на сайте движка.",
     "params": [
        P("temp", "--temp", "Температура", "F", "0.80",
          "Случайность выбора токенов. 0 - жадный детерминированный вывод (код, "
          "факты). Для reasoning-моделей в non-thinking режиме у нас стоит 1.0 с "
          "top-p 0.95 - карточка модели трактует это как свои рекомендации.",
          aliases=["--temperature"], env="LLAMA_ARG_TEMPERATURE", min=0, max=2, step=0.05),
        P("top_k", "--top-k", "Top-K", "I", "40 (0 = выкл)",
          "Отсекать выборку до K самых вероятных токенов до применения остальных "
          "сэмплеров. У большинства современных моделей top-k давно заменён min-p/top-p; "
          "значение 20 у нас соседствует с top-p 0.95.", env="LLAMA_ARG_TOP_K", min=0),
        P("top_p", "--top-p", "Top-P (ядро, nucleus)", "F", "0.95 (1.0 = выкл)",
          "Держать наименьший набор токенов с суммарной вероятностью p. Классика - "
          "0.9-0.95. Вместе с temp задаёт бóльшую часть характера генерации.",
          env="LLAMA_ARG_TOP_P", min=0, max=1, step=0.01),
        P("min_p", "--min-p", "Min-P", "F", "0.05",
          "Отсекать токены с вероятностью ниже p × p_max. Современная альтернатива "
          "top-k/top-p: адаптивно сужает выборку. Частая рекомендация для "
          "reasoning-моделей - min-p 0.0 при temp 1.0/top-p 0.95.", env="LLAMA_ARG_MIN_P", min=0, max=1, step=0.01),
        P("top_nsigma", "--top-n-sigma", "Top-N-Sigma", "F", "-1.0 = выкл",
          "Отсечение по сигмам распределения логитов. Экспериментальный сэмплер, "
          "обычно выключен. Включают для тонкой настройки креативности кодовых моделей.",
          env="LLAMA_ARG_TOP_N_SIGMA", adv=1, step=0.1),
        P("typical_p", "--typical-p", "Типичная выборка (typical, p)", "F", "1.00 = выкл",
          "Выбирать токены, типичные по локальной энтропии, а не просто вероятные. "
          "Иногда даёт более связный длинный текст ценой предсказуемости.",
          aliases=["--typical"], env="LLAMA_ARG_TYPICAL_P", adv=1, min=0, max=1, step=0.01),
        P("xtc_probability", "--xtc-probability", "XTC: вероятность", "F", "0.00 = выкл",
          "XTC удаляет самые вероятные токены с заданной вероятностью, подталкивая "
          "модель в менее шаблонные области. Значения 0.05-0.15 - диапазон экспериментов.",
          env="LLAMA_ARG_XTC_PROBABILITY", adv=1, min=0, max=1, step=0.01),
        P("xtc_threshold", "--xtc-threshold", "XTC: порог", "F", "0.10",
          "Минимальная уверенность, с которой XTC считает токен «слишком вероятным». "
          "Пара к вероятности XTC; значения 0.08-0.15 типичны.",
          env="LLAMA_ARG_XTC_THRESHOLD", adv=1, min=0, step=0.01),
        P("repeat_penalty", "--repeat-penalty", "Штраф за повторы", "F", "1.00 = выкл",
          "Штраф токенам, уже встречавшимся в последних repeat-last-n токенах. "
          "1.0 - выключен. Значения >1.05 заметно искажают код и гайдлайны, "
          "для reasoning-моделей обычно не нужен.", env="LLAMA_ARG_REPEAT_PENALTY", min=0, max=2, step=0.01),
        P("repeat_last_n", "--repeat-last-n", "Окно penalize, токенов", "I", "64 (0 = выкл)",
          "Сколько последних токенов учитывают repeat/presence/frequency штрафы.",
          env="LLAMA_ARG_REPEAT_LAST_N", adv=1, min=0),
        P("presence_penalty", "--presence-penalty", "Штраф за присутствие (presence)", "F", "0.00",
          "Штраф за сам факт появления токена в истории (не за частоту). "
          "Значение 1.5 - агрессивное разнообразие; для кода подойдёт 0..0.3.", env="LLAMA_ARG_PRESENCE_PENALTY", min=-2, max=2, step=0.05),
        P("frequency_penalty", "--frequency-penalty", "Штраф за частоту (frequency)", "F", "0.00",
          "Штраф пропорционально частоте токена в истории. Мягче presence по духу, "
          "но для агентного кодинга обычно оба держат около 0.", env="LLAMA_ARG_FREQUENCY_PENALTY", min=-2, max=2, step=0.05),
        P("dry_multiplier", "--dry-multiplier", "DRY: множитель", "F", "0.00 = выкл",
          "DRY ломает повторы n-грамм в выводе: штраф растёт с длиной уже "
          "встречавшейся последовательности. Полезен для прозы и длинных ответов.",
          env="LLAMA_ARG_DRY_MULTIPLIER", adv=1, min=0, step=0.1),
        P("dry_base", "--dry-base", "DRY: база", "F", "1.75",
          "Основание роста штрафа DRY с длиной повторяющейся n-граммы.",
          env="LLAMA_ARG_DRY_BASE", adv=1, min=1),
        P("dry_allowed_length", "--dry-allowed-length", "DRY: разрешённая длина", "I", "2",
          "Повторы короче этой длины DRY не штрафует.", env="LLAMA_ARG_DRY_ALLOWED_LENGTH", adv=1, min=0),
        P("dry_penalty_last_n", "--dry-penalty-last-n", "DRY: окно, токенов", "I", "64",
          "Окно истории для поиска повторов DRY; 0 отключает штраф.", env="LLAMA_ARG_DRY_PENALTY_LAST_N", adv=1, min=0),
        P("dynatemp_range", "--dynatemp-range", "Динамическая температура: диапазон", "F", "0.00 = выкл",
          "Диапазон вариации температуры в зависимости от энтропии распределения. "
          "Экспериментальный сэмплер для «живой» прозы.", env="LLAMA_ARG_DYNATEMP_RANGE", adv=1, min=0, step=0.1),
        P("dynatemp_exp", "--dynatemp-exp", "Динамическая температура: экспонента", "F", "1.00",
          "Кривизна динамической температуры.", env="LLAMA_ARG_DYNATEMP_EXP", adv=1),
        P("mirostat", "--mirostat", "Mirostat", "S", "0 = выкл",
          "Адаптивный сэмплер по перплексии (1 / 2.0). При включённом Mirostat "
          "top-k/nucleus/typical игнорируются. Нужен единицам сценариев.",
          opts=["0", "1", "2"], env="LLAMA_ARG_MIROSTAT", adv=1),
        P("mirostat_lr", "--mirostat-lr", "Mirostat: скорость обучения", "F", "0.10",
          "Скорость адаптации порога Mirostat.", env="LLAMA_ARG_MIROSTAT_LR", adv=1),
        P("mirostat_ent", "--mirostat-ent", "Mirostat: целевая энтропия", "F", "5.00",
          "Целевая перплексия Mirostat (tau).", env="LLAMA_ARG_MIROSTAT_ENT", adv=1),
        P("adaptive_target", "--adaptive-target", "Adaptive-P: цель", "F", "-1.00 = выкл",
          "Отбирать токены вблизи заданной вероятности (adaptive-p, экспериментально).",
          env="LLAMA_ARG_ADAPTIVE_TARGET", adv=1),
        P("backend_sampling", "--backend-sampling", "Сэмплинг на бэкенде (эксперим.)", "B1", "false",
          "Выполнение сэмплинга на устройстве. Экспериментально; может ускорять "
          "на GPU, но поведение зависит от бэкенда.", aliases=["-bs"], env="LLAMA_ARG_BACKEND_SAMPLING", adv=1),
        P("seed", "--seed", "Сид генератора", "I", "-1 = случайный",
          "Фиксированный сид делает генерацию воспроизводимой - незаменимо для "
          "бенчмарков и отладки. Обычной работе вредит: ответы начинают повторяться "
          "между независимыми запросами.", aliases=["-s"], env="LLAMA_ARG_SEED", adv=1),
        P("sampler_seq", "--sampler-seq", "Порядок сэмплеров", "T", "edskypmxt",
          "Сокращённая нотация цепочки сэмплеров (e=penalties, d=dry, s=top-n-sigma, "
          "k=top-k, y=typical, p=top-p, m=min-p, x=xtc, t=temperature). Порядок важен: "
          "сначала фильтры, температура - почти всегда последней. Менять стоит только "
          "с пониманием цепочки.", aliases=["--sampling-seq"], env="LLAMA_ARG_SAMPLER_SEQ", adv=1),
        P("ignore_eos", "--ignore-eos", "Игнорировать EOS", "B1", "false",
          "Модель не останавливается по EOS, а генерирует до лимита токенов. "
          "Диагностический флаг: у чат-моделей ломает границу турнов.",
          env="LLAMA_ARG_IGNORE_EOS", adv=1),
        P("reasoning", "--reasoning", "Режим рассуждений (thinking)", "S", "auto",
          "on/off/auto: включать ли thinking-блок у модели по её чат-шаблону. "
          "auto определяет по шаблону. Off у нас используется для скорости в "
          "агентных вызовах, где ход мысли не нужен клиенту.",
          opts=["auto", "on", "off"], aliases=["-rea"], env="LLAMA_ARG_REASONING"),
        P("reasoning_format", "--reasoning-format", "Формат thinking в ответе", "S", "auto",
          "none: теги остаются в content. deepseek: ход мысли уходит в "
          "reasoning_content отдельно от ответа. deepseek-legacy: туда же, но с "
          "сохранением тегов в content. Клиенты OpenAI-совместимые ждут deepseek.",
          opts=["auto", "none", "deepseek", "deepseek-legacy"], env="LLAMA_ARG_THINK", adv=1),
        P("reasoning_budget", "--reasoning-budget", "Бюджет thinking, токенов", "I", "-1 = без лимита",
          "-1 без ограничения, 0 - ход мысли сразу закрывается, N>0 - дроп после N "
          "токенов. Жёсткий рычаг баланса скорость/качество у reasoning-моделей.",
          env="LLAMA_ARG_THINK_BUDGET", adv=1),
        P("reasoning_preserve", "--reasoning-preserve", "Сохранять reasoning в истории", "B2", "true",
          "Сохранять ход мысли во всей истории диалога, а не только в последнем "
          "сообщении ассистента. Работает с шаблонами supports_preserve_reasoning. "
          "У нас выключен (--no-reasoning-preserve) ради экономии контекста.",
          neg="--no-reasoning-preserve", env="LLAMA_ARG_REASONING_PRESERVE"),
     ]},
    {"id": "spec", "title": "Спекулятивное декодирование", "desc":
     "Черновик модели (или MTP-головы целевой) предлагает токены, целевая их проверяет "
     "пачкой. На графиках Slate это Drafting и приёмка по позициям. Бесплатного ускорения "
     "не бывает: черновик платит своей генерацией, выигрыш есть только при высокой приёмке.",
     "params": [
        P("spec_type", "--spec-type", "Тип спекуляции", "S", "none",
          "draft-mtp: черновик - MTP-голова самой целевой модели (наш случай, "
          "отдельный файл не нужен). draft-simple/eagle3/dflash: отдельная маленькая "
          "модель (--spec-draft-model). ngram-*: без модели, по истории текста. "
          "none отключает всё.",
          opts=["none", "draft-mtp", "draft-simple", "draft-eagle3", "draft-dflash", "ngram-simple", "ngram-cache"],
          env="LLAMA_ARG_SPEC_TYPE"),
        P("spec_draft_n_max", "--spec-draft-n-max", "Токенов за черновик (макс.)", "I", "3",
          "Сколько токенов предлагает черновик за шаг. Больше - длиннее проверка, "
          "но ниже средняя приёмка хвоста. Оптимум подбирается по acceptance в Slate; "
          "у нас 2 на draft-mtp.", env="LLAMA_ARG_SPEC_DRAFT_N_MAX", min=0),
        P("spec_draft_n_min", "--spec-draft-n-min", "Токенов за черновик (мин.)", "I", "0",
          "Минимум токенов черновика даже при низкой уверенности. Небольшие значения "
          "стабилизируют длину шага на кодовых задачах.", env="LLAMA_ARG_SPEC_DRAFT_N_MIN", adv=1, min=0),
        P("spec_draft_model", "--spec-draft-model", "Черновая модель (локально)", "T", "unused",
          "Путь к маленькой draft-модели для draft-simple/eagle3/dflash. Хороший "
          "черновик - та же семья, в 10-30 раз меньше целевой.",
          aliases=["-md"], env="LLAMA_ARG_SPEC_DRAFT_MODEL", adv=1),
        P("spec_draft_hf", "--spec-draft-hf", "Черновая модель (HF)", "T", "unused",
          "Черновик из Hugging Face вида user/model:QUANT, скачивается сам.",
          aliases=["-hfd", "-hfrd"], env="LLAMA_ARG_SPEC_DRAFT_HF_REPO", adv=1),
        P("spec_draft_ngl", "--spec-draft-ngl", "Слоёв черновика на GPU", "T", "auto",
          "Offload черновой модели: число, auto или all. Черновик маленький - "
          "обычно all, чтобы не платил PCIe дважды.", aliases=["-ngld"], env="LLAMA_ARG_N_GPU_LAYERS_DRAFT", adv=1),
        P("spec_draft_type_k", "--cache-type-k-draft", "KV-кэш черновика (K)", "S", "f16",
          "Тип KV-кэша именно чернового контекста. Независим от основного кэша: "
          "у короткого черновика памятью обычно не жертвуют.",
          opts=["f32", "f16", "bf16", "f8_e4m3", "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1"],
          env="LLAMA_ARG_SPEC_DRAFT_CACHE_TYPE_K", adv=1),
        P("spec_p_split", "--spec-draft-p-split", "Порог разделения черновика", "F", "0.10",
          "Вероятностный порог, с которого draft-simple делит вероятностную массу "
          "на ветки. Экспериментальный параметр, трогать после базового тюнинга.",
          env="LLAMA_ARG_SPEC_DRAFT_P_SPLIT", adv=1, min=0, max=1, step=0.01),
        P("spec_draft_p_min", "--spec-draft-p-min", "Draft P-min (жадный)", "F", "0.00",
          "Минимальная вероятность для жадного принятия draft-токенов при probabilistic "
          "сэмплинге черновика.", env="LLAMA_ARG_SPEC_DRAFT_P_MIN", adv=1, min=0, max=1, step=0.01),
        P("spec_draft_cpu_moe", "--spec-draft-cpu-moe", "Черновик: эксперты на CPU", "B1", "false",
          "Держать MoE-веса черновой модели на CPU (если черновик сам MoE).",
          aliases=["-cmoed"], env="LLAMA_ARG_SPEC_DRAFT_CPU_MOE", adv=1),
        P("spec_draft_n_cpu_moe", "--spec-draft-n-cpu-moe", "Черновик: слоёв экспертов на CPU", "I", "0",
          "Первые N MoE-слоёв черновика на CPU.", aliases=["--spec-draft-ncmoe", "-ncmoed"],
          env="LLAMA_ARG_SPEC_DRAFT_N_CPU_MOE", adv=1, min=0),
        P("spec_draft_type_v", "--cache-type-v-draft", "KV-кэш черновика (V)", "S", "f16",
          "Тип KV-кэша значений именно у чернового контекста.",
          opts=["f32", "f16", "bf16", "f8_e4m3", "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1"],
          aliases=["-ctvd"], env="LLAMA_ARG_SPEC_DRAFT_CACHE_TYPE_V", adv=1),
        P("spec_draft_n_ubatch", "--spec-draft-n-ubatch", "Ubatch черновика", "I", "0 = как основной",
          "Физический батч чернового контекста; меньше - меньше VRAM на драфт-проверку.",
          env="LLAMA_ARG_SPEC_DRAFT_N_UBATCH", adv=1, min=0),
        P("spec_draft_threads", "--spec-draft-threads", "Потоков черновика", "I", "как --threads",
          "Отдельное число CPU-потоков для черновой модели.", aliases=["-td"], env="LLAMA_ARG_SPEC_DRAFT_THREADS", adv=1, min=-1),
     ]},
    {"id": "server", "title": "Сервер и API", "desc":
     "Сеть, авторизация, эндпоинты и жизненный цикл. Часть параметров здесь связана со "
     "Slate жёстко: движок обязан слушать 127.0.0.1:8082, иначе прокси Slate перестанет "
     "его видеть (страница настроек об этом предупреждает при смене порта).",
     "params": [
        P("host", "--host", "Адрес прослушивания", "T", "127.0.0.1",
          "IP, на котором слушает движок. Slate ходит на 127.0.0.1:8082 и подставляет "
          "API-ключ сам, поэтому loopback здесь обязателен в нашей связке. 0.0.0.0 "
          "открывает сервер всей локальной сети - только с API-ключом и пониманием рисков.",
          env="LLAMA_ARG_HOST"),
        P("port", "--port", "Порт движка", "I", "8082 в связке Slate",
          "Порт llama-server. ВНИМАНИЕ: Slate проксирует на 8082 (CONF upstream_port). "
          "Смена порта здесь без правки upstream в Slate положит весь стек: клиенты "
          "ходят на Slate :8080, Slate - на движок :8082.", env="LLAMA_ARG_PORT", min=1, max=65535),
        P("timeout", "--timeout", "Таймаут запросов, с", "I", "3600",
          "Таймаут чтения/записи HTTP-соединения. Длинные генерации и зависания "
          "клиентов завязаны на это значение; обрывы на ровном месте - проверять тут.",
          aliases=["-to"], env="LLAMA_ARG_TIMEOUT", adv=1),
        P("threads_http", "--threads-http", "HTTP-потоков", "I", "-1 = auto",
          "Число потоков обработки HTTP на сервере. При резервном слоте OpenCode "
          "больше 2-4 не нужно; запас уходит в задержку планировщика Windows.",
          env="LLAMA_ARG_THREADS_HTTP", adv=1),
        P("sse_ping_interval", "--sse-ping-interval", "SSE ping, с", "I", "30 (-1 = выкл)",
          "Интервал keep-alive пингов в SSE-стримах. Помогает прокси и клиентам "
          "не рвать длинные стримы по таймауту idle-соединения.",
          env="LLAMA_ARG_SSE_PING_INTERVAL", adv=1),
        P("metrics", "--metrics", "Эндпоинт /metrics", "B1", "false",
          "Prometheus-метрики: токены, секунды, очередь, спекуляция. Slate строит "
          "по ним вкладки Requests/Slots/Hardware - без флага панель слепнет. Всегда включён у нас.",
          env="LLAMA_ARG_ENDPOINT_METRICS"),
        P("slots_endpoint", "--slots", "Эндпоинт /slots", "B2", "true",
          "Мониторинг слотов: состояние, кэш префикса, контекст. Нужно Slate для "
          "вкладки Slots и prefix-cache hit.", neg="--no-slots", env="LLAMA_ARG_ENDPOINT_SLOTS"),
        P("props_endpoint", "--props", "POST /props (смена свойств)", "B1", "false",
          "Разрешает менять глобальные свойства сервера через POST /props на лету "
          "(например, сэмплинг по умолчанию без рестарта). Удобно, но открывает "
          "поверхность изменения конфигурации любому клиенту с ключом.",
          env="LLAMA_ARG_ENDPOINT_PROPS", adv=1),
        P("embeddings_mode", "--embeddings", "Режим только embeddings", "B1", "false",
          "Сервер работает только как эмбеддер (эндпоинты /embeddings), генерация "
          "отключена. Нужен исключительно выделенным embedding-моделям.",
          aliases=["--embedding"], env="LLAMA_ARG_EMBEDDINGS", adv=1),
        P("rerank", "--reranking", "Режим reranking", "B1", "false",
          "Включает эндпоинт переранжирования документов для embedding/rerank-моделей.",
          aliases=["--rerank"], env="LLAMA_ARG_RERANKING", adv=1),
        P("jinja", "--jinja", "Jinja-шаблоны чата", "B2", "true",
          "Движок Jinja для чат-шаблонов из метаданных модели. Выключение возвращает "
          "встроенные простые шаблоны - обычно это регрессия совместимости.",
          neg="--no-jinja", env="LLAMA_ARG_JINJA"),
        P("chat_template", "--chat-template", "Чат-шаблон (имя)", "T", "из модели",
          "Имя встроенного шаблона (chatml, llama3, deepseek… - полный список "
          "в --help) поверх шаблонa из GGUF. Переопределение нужно, когда шаблон "
          "модели битый или клиент ждёт другой формат.",
          env="LLAMA_ARG_CHAT_TEMPLATE", adv=1),
        P("chat_template_file", "--chat-template-file", "Чат-шаблон (файл)", "T", "unused",
          "Путь к Jinja-файлу шаблона. Сильнее --chat-template по приоритету описан "
          "в документации движка; использовать для кастомных форматов.",
          env="LLAMA_ARG_CHAT_TEMPLATE_FILE", adv=1),
        P("sleep_idle_seconds", "--sleep-idle-seconds", "Сон при простое, с", "I", "-1 = выключен",
          "После N секунд простоя модель выгружается из VRAM/RAM (процесс жив и "
          "просыпается по первому запросу). У нас 1200: экономит память под "
          "веса модели, первый запрос после сна платит прогревом весов.",
          env="LLAMA_ARG_SLEEP_IDLE_SECONDS"),
        P("warmup", "--warmup", "Прогрев при старте", "B2", "true",
          "Пустой прогон при старте: инициализирует графы и кэши заранее ценой "
          "времени старта. Выключение ускоряет старт, но первый реальный запрос "
          "платит за прогрев сам.", neg="--no-warmup", env="LLAMA_ARG_WARMUP", adv=1),
        P("api_key_file", "--api-key-file", "Файл API-ключей", "T", "unused",
          "Файл с ключами (по одному на строку, # - комментарий). Путь показывается "
          "как есть; сами ключи Slate не читает в UI и не светит. Slate подставляет "
          "ключ из C:\\llama\\api.key в запросы без Authorization.",
          env="LLAMA_ARG_API_KEY_FILE"),
        P("cors_origins", "--cors-origins", "CORS-origins", "T", "*",
          "Разрешённые Origin для браузерных клиентов через запятую. У нас зажат "
          "до http://127.0.0.1:8080,http://localhost:8080 - страница Slate. * опасно "
          "в связке с API-ключом через прокси Slate: любой сайт сможет дёргать модель.",
          env="LLAMA_ARG_CORS_ORIGINS", adv=1),
        P("api_prefix", "--api-prefix", "Префикс API", "T", '""',
          "Сервер будет отдавать API под этим префиксом без слеша в конце. Slate "
          "проксирует без префикса - включение ломает связку, пока slate это не поддерживает.",
          env="LLAMA_ARG_API_PREFIX", adv=1),
        P("slot_save_path", "--slot-save-path", "Сохранение KV слотов", "T", "disabled",
          "Папка для сохранения KV-кэша слотов на диск (восстановление сессий между рестартами).",
          env="LLAMA_ARG_SLOT_SAVE_PATH", adv=1),
        P("media_path", "--media-path", "Папка локальных медиа", "T", "disabled",
          "Каталог для загрузки локальных медиа по file:// URL. С --media-allow-private-urls "
          "сервер сможет ходить за картинками по http(s) - риск SSRF на публичном сервере.",
          env="LLAMA_ARG_MEDIA_PATH", adv=1),
        P("pooling", "--pooling", "Пулинг для эмбеддингов", "S", "из модели",
          "Способ пулинга эмбеддингов: none/mean/cls/last/rank. Для embedding-сервера.",
          opts=["none", "mean", "cls", "last", "rank"], env="LLAMA_ARG_POOLING", adv=1),
        P("embd_normalize", "--embd-normalize", "Нормализация embeddings", "I", "2",
          "Режим нормализации: -1 none, 0 max-abs int16, 1 taxicab, 2 euclidean, >2 p-norm.",
          env="LLAMA_ARG_EMBD_NORMALIZE", adv=1, min=-1),
        P("offline", "--offline", "Офлайн-режим (только кэш)", "B1", "false",
          "Запретить сетевые обращения: модель берётся только из локального кэша HF. "
          "Полезно для воспроизводимости и машин без сети.",
          env="LLAMA_ARG_OFFLINE", adv=1),
        P("reuse_port", "--reuse-port", "SO_REUSEPORT", "B1", "false",
          "Разрешить нескольким сокетам слушать один порт. Осторожно: скрывает конфликты портов.",
          env="LLAMA_ARG_REUSE_PORT", adv=1),
        P("static_path", "--path", "Статика веб-интерфейса", "T", '""',
          "Путь, с которого сервер раздаёт статику (свой Llama Chat). Slate отдаёт свою "
          "страницу с / - менять без понимания не стоит.",
          env="LLAMA_ARG_STATIC_PATH", adv=1),
        P("ui_config_file", "--ui-config-file", "Конфиг веб-интерфейса", "T", "unused",
          "JSON-файл настроек встроенного UI (дефолты чата). Влияет только на Llama Chat движка.",
          aliases=["--webui-config-file"], env="LLAMA_ARG_UI_CONFIG_FILE", adv=1),
        P("tags", "--tags", "Теги модели", "T", "unused",
          "Информационные теги через запятую (не участвуют в маршрутизации).",
          env="LLAMA_ARG_TAGS", adv=1),
     ]},
    {"id": "logging", "title": "Логи и отладка", "desc":
     "Куда пишется лог движка (его читает отдельный раздел Engine log в Slate), "
     "подробность, цвета и JSONL. Сюда же тайминги производительности.",
     "params": [
        P("log_file", "--log-file", "Файл лога движка", "T", "unused",
          "Путь к серверному логу llama-server. Slate читает именно этот файл во "
          "вкладке Logs и на странице Engine log; смена пути требует перезапуска "
          "Slate с --log-file на новый путь, иначе панель покажет старый файл.",
          env="LLAMA_ARG_LOG_FILE"),
        P("log_verbosity", "--log-verbosity", "Подробность лога", "S", "3 (info)",
          "0 generic, 1 error, 2 warning, 3 info, 4 trace, 5 debug. Для повседневной "
          "работы - 3. Выше - только при разборе проблем: trace/debug забивают диск и "
          "тормозят сервер синхронной записью.",
          opts=["0", "1", "2", "3", "4", "5"], aliases=["-lv"], env="LLAMA_ARG_LOG_VERBOSITY"),
        P("log_colors", "--log-colors", "Цвета в логе", "S", "auto",
          "on/off/auto. В файл обычно пишут off или auto (tty-детект). Slate снимает "
          "ANSI-коды сам при разборе, так что для панели безразлично; для ручного "
          "tail в терминале auto удобнее.",
          opts=["auto", "on", "off"], env="LLAMA_ARG_LOG_COLORS"),
        P("log_jsonl", "--log-jsonl", "Лог как JSONL", "B2", "false",
          "Каждая строка лога - JSON-объект в stdout (и цвета отключаются). Удобно "
          "для машинного разбора логов внешними инструментами вместо парсинга текста. "
          "С файлом --log-file сочетается плохо по смыслу - JSONL идёт в stdout.",
          neg="--no-log-jsonl", env="LLAMA_ARG_LOG_JSONL", adv=1),
        P("verbose", "--verbose", "Максимум подробностей", "B1", "false",
          "Шорткат «verbosity на максимум» - аналог -lv 5 плюс дополнительные дампы. "
          "Только для коротких диагностических сессий.",
          aliases=["-v", "--log-verbose"], env="LLAMA_ARG_VERBOSE", adv=1),
        P("perf", "--perf", "Внутренние тайминги libllama", "B2", "false",
          "Периодические тайминги внутри llama (графики, операции). Диагностический "
          "флаг для поиска просадок самoго движка.", neg="--no-perf", env="LLAMA_ARG_PERF", adv=1),
        P("log_prompts_dir", "--log-prompts-dir", "Логировать промпты в папку", "T", "unused",
          "DIR: каждый промпт пишется отдельным файлом (создаётся автоматически). "
          "Только отладка шаблонов и токенизации - в папке лежат полные тексты "
          "запросов, относитесь как к данным с PII.",
          env="LLAMA_ARG_LOG_PROMPTS_DIR", adv=1),
        P("log_prefix", "--log-prefix", "Префиксы в строках лога", "B2", "true",
          "Печатать ли префиксы (время/уровень/источник) в начале строк лога. Slate "
          "парсит именно префиксный формат.", neg="--no-log-prefix", env="LLAMA_ARG_LOG_PREFIX", adv=1),
        P("log_timestamps", "--log-timestamps", "Временные метки в логе", "B2", "true",
          "Временные метки в логе движка. Отключение убирает первую колонку, которую "
          "разбирает страница Engine log.", neg="--no-log-timestamps", env="LLAMA_ARG_LOG_TIMESTAMPS", adv=1),
     ]},
    {"id": "router", "title": "Router-режим (несколько моделей)", "desc":
     "Экспериментальный режим роутера: один сервер на 127.0.0.1:8082 грузит несколько "
     "моделей из каталога и переключает их по запросу. ВАЖНО: панель Slate рассчитана на "
     "одномодельный llama-server (один /props, одна модель в шапке) - в router-режиме "
     "главные цифры панели могут быть пустыми или устаревшими. Параметры здесь для "
     "полноты картины флагами; включать стоит, понимая это ограничение.",
     "params": [
        P("models_dir", "--models-dir", "Каталог моделей роутера", "T", "disabled",
          "Папка с моделями для router-сервера (подкаталоги-пресеты). Включает "
          "router-режим вместо одной модели из --model.",
          env="LLAMA_ARG_MODELS_DIR", adv=1),
        P("models_preset", "--models-preset", "Файл пресетов роутера", "T", "disabled",
          "INI-файл с пресетами моделей для роутера (флаги на модель).",
          env="LLAMA_ARG_MODELS_PRESET", adv=1),
        P("models_max", "--models-max", "Макс. одновременно загруженных", "I", "4",
          "Сколько моделей держать в памяти одновременно; 0 - без лимита. Несколько "
          "моделей на 8 ГиБ VRAM быстро заканчиваются - следите за models-memory-margin.",
          env="LLAMA_ARG_MODELS_MAX", adv=1, min=0),
        P("models_memory_margin", "--models-memory-margin", "Запас по памяти устройства, MiB", "I", "0",
          "Свободных MiB на устройство, которые роутер держит про запас: LRU-модели "
          "выгружаются, пока новая не влезет с этим запасом.",
          env="LLAMA_ARG_MODELS_MEMORY_MARGIN", adv=1, min=0),
        P("models_autoload", "--models-autoload", "Автозагрузка моделей роутера", "B2", "true",
          "Грузить ли модель роутера при первом обращении (рекомендуется) или "
          "требовать явный load.", neg="--no-models-autoload", env="LLAMA_ARG_MODELS_AUTOLOAD", adv=1),
     ]},
]

PARAMS = {}
for _g in GROUPS:
    for _p in _g["params"]:
        PARAMS[_p["id"]] = _p


def alias_map():
    """Все написания флага (длинное + алиасы) -> id параметра."""
    m = {}
    for g in GROUPS:
        for p in g["params"]:
            m[p["flag"]] = p["id"]
            if p.get("neg"):
                m[p["neg"]] = p["id"]
            for a in p.get("aliases") or []:
                m[a] = p["id"]
    return m


ALIASES = alias_map()


# ----------------------------------------------------------------- пресеты

PRESETS = [
    {"id": "balanced", "label": "Сбалансированный · эта машина",
     "desc": "RTX 3070 8 ГиБ + MoE 35B: все слои на GPU, первые 40 слоёв экспертов на CPU "
             "с кэшем 1 ГиБ, MTP-черновик, контекст 32k, KV q8_0. Текущий боевой тюнинг.",
     "values": {"ngl": "99", "n_cpu_moe": "40", "moe_cache_mib": "1024", "ctx_size": "32768",
                "parallel": "1", "flash_attn": "on", "cache_type_k": "q8_0", "cache_type_v": "q8_0",
                "cache_prompt": "on", "spec_type": "draft-mtp", "spec_draft_n_max": "2",
                "metrics": "on", "slots_endpoint": "on", "sleep_idle_seconds": "1200",
                "log_verbosity": "3", "fit": "off"}},
    {"id": "speed", "label": "Скорость decode",
     "desc": "Короче контекст и больше запас под графы: пик VRAM ниже, decode стабильнее "
             "вечером при чужой нагрузке на GPU.",
     "values": {"ctx_size": "16384", "moe_cache_mib": "2048",
                "spec_type": "draft-mtp", "spec_draft_n_max": "3", "ubatch_size": "512"}},
    {"id": "quality", "label": "Качество выгрузки",
     "desc": "KV в f16 и без отсечений сэмплинга срезают потери длинного контекста; "
             "платите VRAM и скоростью.",
     "values": {"cache_type_k": "f16", "cache_type_v": "f16", "temp": "", "top_p": "", "top_k": ""}},
    {"id": "cpu", "label": "Только CPU",
     "desc": "Ничего на GPU: работает на любой машине и освобождает видеокарту, "
             "decode при этом в разы медленнее на MoE.",
     "values": {"ngl": "0", "cpu_moe": "on", "spec_type": "none", "kv_offload": "off", "flash_attn": "off"}},
]

EXE_DEFAULT = os.path.join(os.environ.get("SLATE_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", slate_platform.exe_name("llama-server"))
BAT_DEFAULT = os.path.join(os.environ.get("SLATE_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "start-engine.bat")
UPSTREAM_PORT_DEFAULT = 8082


def configured_upstream_port(base=None, default=UPSTREAM_PORT_DEFAULT):
    """Порт движка для офлайн-проверок (slate_setup/slate_bench, без запущенного Slate).

    Источники: LLAMA_ENGINE_PORT (его выставляет установщик при сдвиге порта) ->
    --port из bat/значений (base) -> default. Slate UI передаёт порт из CONF явно.
    Схема validate не меняется: default остаётся UPSTREAM_PORT_DEFAULT.
    """
    env = str(os.environ.get("LLAMA_ENGINE_PORT") or "")
    if env.isdigit() and 1 <= int(env) <= 65535:
        return int(env)
    port = str((base or {}).get("port") or "")
    if port.isdigit() and 1 <= int(port) <= 65535:
        return int(port)
    return default


# ----------------------------------------------------------------- парсинг

def _takes_value(p):
    return p["kind"] in ("I", "F", "T", "S")


def parse_argv(tokens):
    """Токены командной строки -> ({id: значение}, [неразобранное]).

    Понимает --flag=value, алиасы (-ngl, -fa, -c…), bool-пары --x/--no-x.
    Значение разбирается в строку; пустое = параметр не задан."""
    vals, unknown = {}, []
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if "=" in tok and tok.startswith("-"):
            name, attached = tok.split("=", 1)
        else:
            name, attached = tok, None
        pid = ALIASES.get(name)
        if pid is None:
            unknown.append(tok)
            i += 1
            continue
        p = PARAMS[pid]
        neg = p["kind"] == "B2" and (name == p.get("neg") or name.startswith("--no-")
                                     or name.startswith("-no") or name in ("-nocb", "-nkvo"))
        if neg:
            vals[pid] = "off"; i += 1; continue
        if p["kind"] in ("B1", "B2"):
            vals[pid] = "on"; i += 1; continue
        if attached is not None:
            vals[pid] = attached; i += 1; continue
        if i + 1 < n:
            vals[pid] = tokens[i + 1]; i += 2; continue
        vals[pid] = ""; i += 1
    return vals, unknown


_TOKEN_RE = re.compile(r'"([^"]*)"|(\S+)')


def tokenize(cmdline_text):
    return [a or b for a, b in _TOKEN_RE.findall(cmdline_text)]


def _logical_lines(text):
    """Строки .bat с учётом продолжений ^ в конце -> (start, end, joined)."""
    physical = text.splitlines()
    i = 0
    while i < len(physical):
        j = i
        joined = physical[i]
        while physical[j].rstrip().endswith("^") and j + 1 < len(physical):
            j += 1
            joined = joined.rstrip()[:-1] + " " + physical[j]
        yield i, j, joined
        i = j + 1


def _launch_toks(line):
    """Токены строки запуска llama-server или None.

    rem/::/echo/set (в т.ч. с @, без учёта регистра) - не запуск; строкой
    запуска считаем только ту, чей exe-токен (первый, кавычки допустимы)
    заканчивается на llama-server(.exe)."""
    toks = tokenize(line)
    if not toks:
        return None
    low = toks[0].lstrip("@").lower()
    if low.startswith("::") or low in ("rem", "echo", "set"):
        return None
    base = low.replace("\\", "/").rsplit("/", 1)[-1]
    return toks if base in ("llama-server", "llama-server.exe") else None


def parse_bat(text):
    """Значения из start-engine.bat: ищем логическую строку запуска llama-server.exe."""
    for _s, _e, line in _logical_lines(text):
        toks = _launch_toks(line)
        if toks is not None:
            return parse_argv(toks[1:])
    return {}, []


def bat_exe(text):
    """Путь исполняемого файла движка из start-engine.bat ('' — не нашли).

    Нужен переключению движков: конфигурация сервера — это exe в строке запуска
    батника, а не догадка по установленным каталогам.
    """
    for _s, _e, line in _logical_lines(text):
        toks = _launch_toks(line)
        if toks:
            return str(toks[0] or "").strip().strip('"')
    return ""


# --------------------------------------------------------------- генерация

def _quote(v):
    v = str(v)
    return '"%s"' % v if re.search(r"[\s^&|<>]", v) else v


def build_chunks(values):
    """Значения -> список кусков вида '--flag value' в порядке схемы."""
    values = {k: ("" if v is None else str(v).strip()) for k, v in (values or {}).items()}
    hf_wins = bool(values.get("hf_repo"))
    chunks = []
    for g in GROUPS:
        for p in g["params"]:
            v = values.get(p["id"], "")
            if v == "":
                continue
            if p["id"] == "model" and hf_wins:
                continue                      # --hf-repo перекрывает локальный путь
            if p["kind"] == "B2":
                chunks.append(p["flag"] if v == "on" else (p.get("neg") or ""))
            elif p["kind"] == "B1":
                if v in ("on", "true", "1", "yes"):
                    chunks.append(p["flag"])
            else:
                chunks.append("%s %s" % (p["flag"], _quote(v)))
    return [c for c in chunks if c]


def build_argv(values, exe=EXE_DEFAULT):
    """Значения -> argv для subprocess.Popen (без shell-кавычек).

    Единый источник правды для реального запуска движка: порядок и фильтрация
    совпадают с build_chunks/command_text, но значения передаются аргументами.
    """
    values = {k: ("" if v is None else str(v).strip()) for k, v in (values or {}).items()}
    hf_wins = bool(values.get("hf_repo"))
    argv = [str(exe or EXE_DEFAULT)]
    for g in GROUPS:
        for p in g["params"]:
            v = values.get(p["id"], "")
            if v == "":
                continue
            if p["id"] == "model" and hf_wins:
                continue                      # --hf-repo перекрывает локальный путь
            if p["kind"] == "B2":
                flag = p["flag"] if v == "on" else (p.get("neg") or "")
                if flag:
                    argv.append(flag)
            elif p["kind"] == "B1":
                if v in ("on", "true", "1", "yes"):
                    argv.append(p["flag"])
            else:
                argv.extend([p["flag"], v])
    return argv


def build_launch(values, exe=EXE_DEFAULT):
    """Команда запуска движка из сохранённых настроек (argv + command text)."""
    exe_path = str(exe or EXE_DEFAULT)
    return {
        "argv": build_argv(values, exe=exe_path),
        "command": command_text(values, exe=exe_path),
        "exe": exe_path,
    }


def command_text(values, exe=EXE_DEFAULT):
    chunks = build_chunks(values)
    return " ".join([_quote(exe)] + chunks)


_DRAFT_RE = re.compile(r"(dflash|-mtp|mtp[-_.]|eagle|[-_/]draft[-_.]|[._-]draft$)")


def _looks_draft(name):
    """Draft-голова (DFlash/MTP/EAGLE): не основная модель, токенайзера в файле нет."""
    return bool(_DRAFT_RE.search(str(name or "").lower().replace("\\", "/")))


_AUX_RE = re.compile(r"(mmproj|vocab|refusal|tokenizer|projector)")


def _looks_aux(name):
    """Вспомогательный GGUF (vocab/mmproj/refusal): не основная модель, весов в файле нет."""
    base = str(name or "").lower().replace("\\", "/").rsplit("/", 1)[-1]
    return bool(_AUX_RE.search(base))


def validate(values, upstream_port=UPSTREAM_PORT_DEFAULT, gpu_count=None):
    """Проверка значений: ошибки блокируют применение, предупреждения - просто честно показывают."""
    errors, warnings = [], []
    values = values or {}
    for pid, raw in values.items():
        if pid not in PARAMS:
            errors.append("Неизвестный параметр: %s" % pid)
            continue
        v = "" if raw is None else str(raw).strip()
        if not v:
            continue
        p = PARAMS[pid]
        if "\n" in v or '"' in v:
            errors.append("%s: значение содержит кавычку или перевод строки - в .bat это опасно" % p["flag"])
        if p["kind"] in ("I", "F"):
            try:
                num = float(v)
            except ValueError:
                errors.append("%s: ожидалось число, получено «%s»" % (p["flag"], v)); continue
            if p["kind"] == "I" and num != int(num):
                errors.append("%s: ожидалось целое число" % p["flag"])
            if p.get("min") is not None and num < p["min"]:
                errors.append("%s: минимум %s" % (p["flag"], p["min"]))
            if p.get("max") is not None and num > p["max"]:
                errors.append("%s: максимум %s" % (p["flag"], p["max"]))
        if p["kind"] == "S" and v not in (p.get("opts") or []):
            errors.append("%s: недопустимое значение «%s» (допустимо: %s)"
                          % (p["flag"], v, ", ".join(p.get("opts") or [])))
    v = {k: ("" if x is None else str(x).strip()) for k, x in values.items()}
    if v.get("model") and _looks_draft(v["model"]):
        errors.append("--model указывает на draft-файл (%s): у него нет токенайзера, движок не загрузится. "
                      "Выберите основную модель; draft-модель задают через --spec-draft-model"
                      % os.path.basename(v["model"]))
    if v.get("model") and _looks_aux(v["model"]):
        errors.append("--model указывает на вспомогательный файл (%s): это не основной GGUF с весами (vocab/mmproj). Выберите файл основной модели"
                      % os.path.basename(v["model"]))
    if v.get("model") and v.get("hf_repo"):
        errors.append("--model и --hf-repo заданы одновременно: применяется --hf-repo, локальный путь будет пропущен")
    if v.get("fit") == "on" and v.get("ngl") and v["ngl"] != "auto":
        warnings.append("--fit on при явном --n-gpu-layers %s: подгонка не выполняется (abort в логе движка). "
                        "Выберите fit off или уберите -ngl" % v["ngl"])
    if v.get("ngl") and not re.fullmatch(r"\d+|auto|all", v["ngl"]):
        errors.append("--n-gpu-layers: ожидалось число, auto или all")
    st = v.get("spec_type", "")
    if st in ("draft-simple", "draft-eagle3", "draft-dflash") and not v.get("spec_draft_model") and not v.get("spec_draft_hf"):
        warnings.append("Тип спекуляции %s требует черновую модель (--spec-draft-model или --spec-draft-hf)" % st)
    if v.get("spec_draft_n_max") and st in ("", "none"):
        warnings.append("--spec-draft-n-max задан, но --spec-type не включён: эффекта не будет")
    if v.get("cpu_moe") == "on" and v.get("ngl") == "all":
        warnings.append("Все слои на GPU + все эксперты на CPU: GPU при этом почти не занят - проверьте замысел")
    try:
        if int(float(v.get("moe_cache_mib") or 0)) > 0 and v.get("cpu_moe") != "on" and not v.get("n_cpu_moe"):
            warnings.append("--moe-cache-mib задан, но эксперты не на CPU (--cpu-moe/--n-cpu-moe): кэшу нечего кэшировать")
    except ValueError:
        pass
    if v.get("port") and v["port"].isdigit() and int(v["port"]) != upstream_port:
        warnings.append("Порт %s != %s: Slate проксирует на %s - после рестарта стек не поднимется, пока не поправлен upstream"
                        % (v["port"], upstream_port, upstream_port))
    if v.get("host") and v["host"] not in ("127.0.0.1", "localhost", "::1"):
        warnings.append("Хост %s открывает сервер за пределами loopback - нужен API-ключ и понимание рисков" % v["host"])
    if v.get("flash_attn") == "off":
        warnings.append("Flash Attention выключен: prefill на длинных контекстах заметно медленнее")
    if v.get("cache_type_k") == "f32" or v.get("cache_type_v") == "f32":
        warnings.append("KV в f32: вдвое больше памяти, чем f16 - на 8 ГиБ VRAM это частая причина OOM на длинном контексте")
    try:
        ctx, par = int(float(v.get("ctx_size") or 0)), int(float(v.get("parallel") or 1))
        if ctx and par > 1 and ctx < 4096 * par:
            warnings.append("Контекст %s на %s слотов: места на диалог может не хватить" % (ctx, par))
    except ValueError:
        pass
    if gpu_count:
        mg = v.get("main_gpu") or ""
        if mg.lstrip("-").isdigit() and int(mg) >= gpu_count:
            errors.append("--main-gpu %s: на этой машине GPU: %d (индексы 0..%d)" % (mg, gpu_count, gpu_count - 1))
        ts = v.get("tensor_split") or ""
        if ts:
            parts = [x for x in ts.split(",") if x.strip()]
            if len(parts) != gpu_count:
                warnings.append("--tensor-split задаёт %d долей, а GPU на машине: %d" % (len(parts), gpu_count))
    if v.get("models_dir"):
        warnings.append("Router-режим (--models-dir): панель Slate рассчитана на одномодельный сервер - шапка и карта весов могут показывать не то")
    return errors, warnings


def render_bat(values, original_text, exe=EXE_DEFAULT):
    """Новый текст start-engine.bat: шапка (rem-комментарии) сохраняется, команда перегенерируется."""
    chunks = build_chunks(values)
    eol = "\r\n" if "\r\n" in original_text else "\n"
    exe_q = _quote(exe)
    cmd_lines = ["%s ^" % exe_q] + ["  %s ^" % c for c in chunks[:-1]] + ["  %s" % chunks[-1]] if chunks else [exe_q]
    physical = original_text.splitlines()
    span = None
    for s, e, line in _logical_lines(original_text):
        if _launch_toks(line) is not None:
            span = (s, e)
            break
    if span is None:
        out = physical + ["@echo off", exe_q] + ["  %s ^" % c for c in chunks[:-1]] + (["  %s" % chunks[-1]] if chunks else [])
        return eol.join(out) + eol
    s, e = span
    out = physical[:s] + cmd_lines + physical[e + 1:]
    return eol.join(out) + eol


def make_diff(old_text, new_text, path=BAT_DEFAULT):
    return "\n".join(difflib.unified_diff(old_text.splitlines(), new_text.splitlines(),
                                         fromfile=path, tofile=path + " (новый)", lineterm=""))


def apply_bat(path, values, confirm=False, exe=EXE_DEFAULT):
    """Применить значения к .bat. Без confirm - только превью с диффом; с confirm - бэкап + запись."""
    original, codec = read_bat_text(path)
    new_text = render_bat(values, original, exe)
    diff = make_diff(original, new_text, path)
    result = {"diff": diff, "changed": original != new_text, "bat_text": new_text,
              "command": command_text(values, exe), "chunks": build_chunks(values)}
    if confirm and result["changed"]:
        backup = "%s.%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
        with open(backup, "w", encoding=codec, newline="") as fh:
            fh.write(original)
        tmp = path + ".tmp-slate"
        with open(tmp, "w", encoding=codec, newline="") as fh:
            fh.write(new_text)
        os.replace(tmp, path)
        result["backup"] = backup
    return result


_SECRET_FLAGS = {"--api-key", "--hf-token", "-hft"}


def redact_tokens(tokens):
    """Маскирует значения секретных флагов (--api-key, --hf-token) в командной строке.

    Ключ, переданный инлайном (а не файлом), не должен попадать ни в /api/settings,
    ни в raw-строку процесса: Slate показывает командную строку в UI."""
    out, mask_next = [], False
    for tok in tokens:
        if mask_next:
            out.append("***")
            mask_next = False
            continue
        low = tok.split("=", 1)[0]
        if low in _SECRET_FLAGS:
            if "=" in tok:
                out.append(low + "=***")
            else:
                out.append(tok)
                mask_next = True
        else:
            out.append(tok)
    return out


def read_bat_text(path):
    """Текст .bat с сохранением исходной кодировки: UTF-8, иначе Windows ANSI (mbcs).

    Чтение с errors='replace' и запись обратно навсегда испортили бы русские
    комментарии в ANSI-файле; возвращаем кодек, чтобы писать тем же."""
    raw = open(path, "rb").read()
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("mbcs", "replace"), "mbcs"


def current_from_process():
    """Сейчас запущенный llama-server: командная строка -> значения + pid/exe."""
    try:
        import psutil
    except Exception:
        return None
    for proc in psutil.process_iter(["name", "pid", "cmdline"]):
        name = (proc.info.get("name") or "").lower()
        if name.startswith("llama-server"):
            cmd = proc.info.get("cmdline") or []
            safe = redact_tokens(cmd)
            vals, unknown = parse_argv(safe[1:])
            return {"pid": proc.info.get("pid"), "exe": cmd[0] if cmd else EXE_DEFAULT,
                    "values": vals, "unknown": unknown, "raw": " ".join(safe),
                    "port": _cmdline_port(cmd)}
    return None


def _cmdline_port(cmd):
    for i, tok in enumerate(cmd):
        if tok in ("--port",) and i + 1 < len(cmd):
            return cmd[i + 1]
        if tok.startswith("--port="):
            return tok.split("=", 1)[1]
    return ""


def schema_public():
    return {"groups": GROUPS, "presets": PRESETS, "auto_keys": AUTO_KEYS,
            "modes": {k: {"label": v["label"], "desc": v["desc"], "vram_factor": v["vram_factor"],
                          "ctx_cap": v["ctx_cap"], "reserve_gib": v["reserve_gib"], "cache": v["cache"]}
                      for k, v in MODES.items()},
            "params": {pid: p for pid, p in PARAMS.items()}}


# ------------------------------------------- общие и per-модель настройки
# Общие настройки не зависят от модели и переживают её смену: CPU-потоки,
# сервер, логи, router-режим и alias (клиентское имя). Все остальные ключи
# привязаны к конкретной модели и хранятся как её метаданные: при удалении
# модели её профиль удаляется вместе с ней.
COMMON_GROUPS = ("cpu", "server", "logging", "router")
_IDENTITY_KEYS = ("model", "hf_repo", "hf_file")
PARAM_GROUPS = {p["id"]: g["id"] for g in GROUPS for p in g["params"]}


def is_common_key(pid):
    return pid == "alias" or PARAM_GROUPS.get(pid) in COMMON_GROUPS


def split_values(values):
    """(общие, per-модель) непустые значения без ключей-идентичности модели."""
    common, per = {}, {}
    for k, v in (values or {}).items():
        if k not in PARAMS or v in (None, "") or k in _IDENTITY_KEYS:
            continue
        (common if is_common_key(k) else per)[k] = v
    return common, per


def profile_key(path):
    return os.path.normpath(str(path or "")).lower()


def _series_of(name):
    base = os.path.basename(str(name or "")).lower()
    base = re.sub(r"-\d{5}-of-\d{5}(\.gguf)$", r"\1", base)
    return base[:-5] if base.endswith(".gguf") else base


def load_model_meta(path):
    """Метаданные моделей: {"common": {...}, "common_updated": ts,
    "profiles": {profile_key(model_path): {"model", "values", "updated"}}}."""
    try:
        with open(path, encoding="utf-8") as fh:
            meta = json.load(fh)
        if isinstance(meta, dict) and isinstance(meta.get("profiles"), dict):
            meta.setdefault("common", {})
            return meta
    except Exception:
        pass
    return {"common": {}, "profiles": {}}


def save_model_meta(path, meta):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def get_model_profile(meta_path, model_path):
    return load_model_meta(meta_path).get("profiles", {}).get(profile_key(model_path))


def put_model_profile(meta_path, model_path, values):
    """Сохранить per-модель часть values (+ общие, если они заданы) для модели."""
    if not model_path:
        return None
    meta = load_model_meta(meta_path)
    common, per = split_values(values)
    entry = {"model": os.path.normpath(str(model_path)), "values": per,
             "updated": time.time()}
    meta.setdefault("profiles", {})[profile_key(model_path)] = entry
    if common:
        meta["common"] = common
        meta["common_updated"] = time.time()
    save_model_meta(meta_path, meta)
    return entry


def drop_model_profiles(meta_path, deleted_paths):
    """Убрать профили удалённых файлов моделей (по пути и по серии в той же папке)."""
    meta = load_model_meta(meta_path)
    profiles = meta.get("profiles", {})
    if not profiles:
        return 0
    keys = {profile_key(p) for p in deleted_paths or []}
    dirs_series = {(os.path.normpath(os.path.dirname(str(p))).lower(), _series_of(p))
                   for p in deleted_paths or []}
    doomed = [k for k, e in profiles.items()
              if k in keys
              or (os.path.normpath(os.path.dirname(e.get("model", ""))).lower(),
                  _series_of(e.get("model", ""))) in dirs_series]
    for k in doomed:
        del profiles[k]
    if doomed:
        save_model_meta(meta_path, meta)
    return len(doomed)


# ------------------------------------------------------------- режимы по ТТХ

# Ключевые параметры, которые показывают и подбирают автоматические режимы
# (вкладка Настроек в режиме != Ручной показывает только их).
AUTO_KEYS = ["model", "hf_repo", "alias", "ngl", "cpu_moe", "n_cpu_moe", "moe_cache_mib",
             "ctx_size", "parallel", "cache_type_k", "cache_type_v", "flash_attn", "fit",
             "fit_target", "ubatch_size", "spec_type", "spec_draft_n_max",
             "temp", "top_p", "top_k", "min_p", "reasoning", "sleep_idle_seconds",
             "log_file", "log_verbosity", "threads"]

MODES = {
    "balanced": {"label": "Сбалансированный",
                 "desc": "Дефолт для агентной работы: контекст 32k, KV q8_0, запас VRAM ~12% + 0.4 ГиБ под графы. Скорость и качество без крайностей.",
                 "vram_factor": 0.88, "ctx_cap": 32768, "fit_target": "512",
                 "moe_cache_share": 0.25, "cache": "q8_0", "reserve_gib": 0.4, "draft_n": 2, "kv_share": 0.35},
    "speed": {"label": "Скорость",
              "desc": "Короткий контекст 16k и большой кэш экспертов: максимальный decode здесь и сейчас, запас всего ~6% VRAM - выше риск OOM при чужой нагрузке на GPU.",
              "vram_factor": 0.94, "ctx_cap": 16384, "fit_target": "256",
              "moe_cache_share": 0.45, "cache": "q8_0", "reserve_gib": 0.3, "draft_n": 3, "kv_share": 0.30},
    "quality": {"label": "Качество",
                "desc": "KV в f16 и контекст до 64k: минимум потерь на длинных диалогах. Платите VRAM и скоростью prefill; если f16 не влезает - откат на q8_0.",
                "vram_factor": 0.82, "ctx_cap": 65536, "fit_target": "1024",
                "moe_cache_share": 0.15, "cache": "f16", "reserve_gib": 0.5, "draft_n": 2, "kv_share": 0.50},
}

GIB = 1024.0 ** 3
# CUDA-контекст + буферы вычислений/графов: не входят в веса и KV, но занимают VRAM.
# Измерено на RTX 3070 8 ГиБ (setup_bench, ngl и KV как в плане): разрыв план/факт 0.68-0.77 ГиБ.
OVERHEAD_GIB = 0.75
_KV_FACTOR = {"q8_0": 1.0, "f16": 1.9, "bf16": 1.9, "f32": 3.8}
# MTP/reasoning больше не угадываем по именам семейств: recommend() берёт
# метаданные из GGUF (has_mtp - тензоры *.nextn.*, reasoning_template -
# маркеры в chat-шаблоне); для удалённых моделей - теги репозитория.


def _kv_bytes(meta, ctx, cache_type):
    per = meta.get("kv_per_token_q8") or 0
    if not per:                       # удалённая модель: эвристика ~48 КБ/токен на 27 ГиБ весов
        per = (meta.get("size") or 0) * 1.8e-6
    return per * ctx * _KV_FACTOR.get(cache_type, 1.0)


def recommend(meta, profile, mode="balanced"):
    """Подбор флагов по ТТХ.

    meta: {size, expert_bytes, dense_bytes, emb_bytes, n_layer, moe_layers,
           kv_per_token_q8, ctx_max, is_moe, arch, name, quant} - байты по заголовку
    GGUF для локальных; для HF - размер серии + архитектура (эвристики помечены в notes).
    profile: {vram_max (самая большая GPU), ram_bytes, logical_cpus, gpu_count}.
    Возвращает {mode, values, notes, warnings, estimates}.
    """
    cfg = MODES.get(mode) or MODES["balanced"]
    size = float(meta.get("size") or 0)
    vram = float(profile.get("vram_max") or 0)
    ram = float(profile.get("ram_bytes") or 0)
    notes, warnings = [], []
    free_now = float(profile.get("vram_free_max") or 0)
    if vram and free_now and not profile.get("engine_running"):
        # память, занятая другими процессами (браузер и т.п.), не должна попадать в план:
        # иначе драйвер молча выгружает часть весов в RAM и decode падает в разы
        if free_now < vram - 0.25 * GIB:
            notes.append("Свободно сейчас %.2f из %.1f ГиБ VRAM: план строится по свободной памяти, "
                         "чужие процессы занимают %.2f ГиБ."
                         % (free_now / GIB, vram / GIB, (vram - free_now) / GIB))
        vram = min(vram, free_now)
    elif vram and profile.get("engine_running"):
        warnings.append("Движок запущен: план по общей VRAM, память чужих процессов не учитывается. "
                        "Для подбора под текущую нагрузку остановите движок и повторите.")
    # вариант B: слои задаём явно (-ngl), автоподгонка выключена. При явном -ngl движок её всё
    # равно не выполняет (проверено в логе), а план считает память сам - поэтому fit off честнее
    values = {"parallel": "1", "flash_attn": "on", "fit": "off"}
    est = {"mode": mode}

    if not vram:
        values.update({"ngl": "0", "cache_type_k": "q8_0", "cache_type_v": "q8_0",
                       "ctx_size": str(min(cfg["ctx_cap"], int(meta.get("ctx_max") or cfg["ctx_cap"])))})
        if profile.get("logical_cpus"):
            values["threads"] = str(profile["logical_cpus"])
        notes.append("GPU не видна: CPU-режим (все слои и эксперты в RAM). Скорость decode будет низкой; "
                     "контекст ограничен --fit и RAM.")
        if size and ram and size > ram * 0.9:
            warnings.append("Веса (%.1f ГиБ) почти не влезают в RAM (%.1f ГиБ): пойдёт mmap-стриминг с диска." % (size / GIB, ram / GIB))
        return {"mode": mode, "label": cfg["label"], "values": values, "notes": notes,
                "warnings": warnings, "estimates": est}

    budget = vram * cfg["vram_factor"] - (cfg["reserve_gib"] + OVERHEAD_GIB) * GIB
    cache = cfg["cache"]
    ctx = min(cfg["ctx_cap"], int(meta.get("ctx_max") or cfg["ctx_cap"]))
    kv_share = cfg.get("kv_share", 0.35)
    kv = _kv_bytes(meta, ctx, cache)
    while ctx > 4096 and kv > budget * kv_share:
        ctx //= 2
        kv = _kv_bytes(meta, ctx, cache)
    if cache == "f16" and kv > budget * kv_share:
        cache = "q8_0"
        kv = _kv_bytes(meta, ctx, cache)
        notes.append("KV в f16 не влез в бюджет VRAM - откатились на q8_0 (потери качества минимальны).")
    values.update({"ctx_size": str(ctx), "cache_type_k": cache, "cache_type_v": cache})
    notes.append("Контекст %s токенов, KV-кэш %s (%s, оценка)." % (format(ctx, ",").replace(",", " "), "%.2f ГиБ" % (kv / GIB), cache))
    avail = max(0.0, budget - kv)
    notes.append("Бюджет под веса на GPU: %.2f ГиБ из %.1f ГиБ VRAM (режим держит ~%.0f%%, запас %.1f ГиБ под соседей по GPU и %.2f ГиБ под CUDA-контекст и буферы)."
                 % (avail / GIB, vram / GIB, cfg["vram_factor"] * 100, cfg["reserve_gib"], OVERHEAD_GIB))

    expert = float(meta.get("expert_bytes") or 0)
    dense = float(meta.get("dense_bytes") or 0)
    n_layer = int(meta.get("n_layer") or 0)
    moe_layers = int(meta.get("moe_layers") or 0)
    if meta.get("is_moe") and expert and moe_layers:
        # кэш экспертов занимает ту же VRAM, что и резидентные слои: вычитаем его долю из бюджета экспертов
        cache_reserve = cfg["moe_cache_share"] * avail
        exp_gpu = max(0.0, avail - dense - cache_reserve)
        if avail - dense >= expert:
            values["ngl"] = str(n_layer + 1 if n_layer else 99)   # +1: output-слой тоже на GPU
            notes.append("MoE целиком влезает на GPU с этим контекстом: все %d слоёв на GPU, кэш экспертов не нужен." % (n_layer or moe_layers))
            est.update({"expert_gpu_gib": expert / GIB, "dense_gpu_gib": dense / GIB})
        else:
            per_layer = expert / moe_layers
            gpu_layers = int(exp_gpu // per_layer) if per_layer else 0
            ncmoe = max(0, moe_layers - gpu_layers)
            values["ngl"] = str(n_layer + 1 if n_layer else 99)
            values["n_cpu_moe"] = str(ncmoe)
            cache_mib = int(min(cache_reserve, max(0.0, expert - exp_gpu)) // (1024 * 1024))
            values["moe_cache_mib"] = str(cache_mib)
            notes.append("MoE: dense-слои на GPU (%.2f ГиБ), эксперты первых %d из %d слоёв - на CPU, горячие эксперты - в GPU-кэше %d MiB."
                         % (dense / GIB, ncmoe, moe_layers, cache_mib))
            est.update({"expert_gpu_gib": exp_gpu / GIB, "dense_gpu_gib": dense / GIB,
                        "expert_cpu_gib": (expert - exp_gpu) / GIB, "ncmoe": ncmoe, "gpu_moe_layers": gpu_layers})
    elif meta.get("is_moe"):
        values["ngl"] = "99"
        values["cpu_moe"] = "on"
        values["moe_cache_mib"] = str(int(cfg["moe_cache_share"] * avail // (1024 * 1024)))
        notes.append("Это MoE-модель, но её заголовок недоступен (удалённая): все эксперты на CPU + GPU-кэш %s MiB. "
                     "После загрузки файла локально подбор точнее (--n-cpu-moe по слоям)." % values["moe_cache_mib"])
        est.update({"approx": True})
    else:
        if size and size <= avail:
            values["ngl"] = str(n_layer + 1 if n_layer else 99)
            notes.append("Плотная модель целиком влезает в бюджет: все слои на GPU.")
        elif n_layer and size:
            ngl = max(0, int(n_layer * avail / size))
            values["ngl"] = str(ngl)
            notes.append("Плотная модель больше бюджета: на GPU %d из %d слоёв, остальные - RAM (decode упрётся в шину)." % (ngl, n_layer))
            est.update({"ngl": ngl})
        else:
            values["ngl"] = "auto"
            notes.append("Число слоёв удалённой модели неизвестно: --n-gpu-layers auto + --fit подгонят под VRAM.")
        est.update({"size_gib": size / GIB})

    # Возможности - из метаданных модели (GGUF: has_mtp/reasoning_template;
    # удалённая модель: slate.py проставляет их по тегам репозитория), не по именам.
    if meta.get("has_mtp"):
        values["spec_type"] = "draft-mtp"
        values["spec_draft_n_max"] = str(cfg["draft_n"])
        notes.append("В модели есть MTP-тензоры (nextn): включён draft-mtp (n=%s)." % cfg["draft_n"])
    else:
        notes.append("MTP-тензоров в модели не видно: draft-mtp автоматически не включаем (нужна отдельная draft-модель - см. Ручной режим).")

    if meta.get("reasoning_template"):
        if mode == "quality":
            notes.append("Сэмплинг не задаём: у reasoning-моделей карточка модели и клиент обычно задают свои значения.")
        else:
            values.update({"temp": "1.0", "top_p": "0.95", "top_k": "20", "min_p": "0.0"})
            notes.append("Сэмплинг по рекомендациям reasoning-моделей: temp 1.0 / top-p 0.95 / top-k 20 / min-p 0 (клиентские значения в запросе их перекроют).")
    else:
        notes.append("Сэмплинг не трогаем: дефолты движка или значения клиента.")

    if size and ram and size > ram * 0.9:
        warnings.append("Веса (%.1f ГиБ) почти равны RAM (%.1f ГиБ): поверх ляжет KV и кэш - возможен активный свап/mmap-стриминг." % (size / GIB, ram / GIB))
    if values.get("moe_cache_mib") == "0":
        values.pop("moe_cache_mib", None)
    est.update({"ctx": ctx, "kv_gib": round(kv / GIB, 2), "budget_gib": round(budget / GIB, 2),
                "cache_type": cache, "size_gib": round(size / GIB, 2)})
    return {"mode": mode, "label": cfg["label"], "values": values, "notes": notes,
            "warnings": warnings, "estimates": est}
