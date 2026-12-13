# Slate

Локальная панель управления LLM-стеком для Windows: чат, каталог моделей, настройки
движка, мониторинг и установщик.

## Что внутри

| Путь | Назначение |
| --- | --- |
| `monitor/slate.py` | HTTP-сервер Slate (:8090): веб-панель, API, прокси на движок, состояние, учёт токенов |
| `monitor/slate_catalog.py` | каталог Hugging Face, локальный скан `models/`, загрузчик файлов |
| `monitor/slate_settings.py` | схема настроек llama-server, разбор/сборка `start-engine.bat` |
| `monitor/web/` | веб-интерфейс (vanilla JS): чат, модели, настройки, монитор |
| `installer/` | Inno Setup мастер + установочные скрипты и payload |
| `tests/` | скриптовые тесты (без pytest): `python tests\test_*.py` |

`bin/` (llama.cpp), `models/` и `logs/` в репозиторий не входят — их ставит
установщик или пользователь.

## Запуск из исходников

```powershell
# 1. Python 3.12+ (64-bit) и llama.cpp уже должны быть на машине
# 2. Настройки движка: monitor\slate.settings.json
# 3. Старт панели
python monitor\slate.py
# http://127.0.0.1:8090/
```

## Тесты

```powershell
Get-ChildItem tests\test_*.py | ForEach-Object { python $_.FullName }
```

## Документы

- `docs/superpowers/plans/` — планы работ (жизненный цикл моделей, провайдер
  Strata, онлайн-установщик).
- `installer/docs/` — дизайн установщика.

## Лицензия

Проект — MIT, Copyright (c) 2026 SidneyXP (см. `LICENSE`).
Интерфейс основан на Basalt (MIT) — см. `NOTICE`.
