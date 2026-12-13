@echo off
rem ============================================================
rem  Роутер llama.cpp: один процесс, модели из models-preset.ini,
rem  --models-max 1. Сгенерировано Slate из общих флагов start-engine.bat;
rem  файл перезаписывается при каждом старте роутера - правки сюда не вносить.
rem  API роутера: http://127.0.0.1:8082/v1 (нужен Authorization: Bearer из C:/llama/api.key)
rem  Slate (прокси): http://127.0.0.1:8090/
rem  Модель не грузится при старте роутера: /models/load (Slate: кнопка загрузки).
rem ============================================================
C:\llama\bin\llama-server.exe ^
  --host 127.0.0.1 ^
  --port 8082 ^
  --metrics ^
  --sleep-idle-seconds 1200 ^
  --api-key-file C:\llama\api.key ^
  --cors-origins http://127.0.0.1:8090,http://localhost:8090 ^
  --log-file C:\llama\logs\server.log ^
  --models-preset C:\llama\monitor\models-preset.ini ^
  --models-max 1 ^
  --no-models-autoload
