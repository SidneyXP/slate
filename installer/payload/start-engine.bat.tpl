@echo off
rem ============================================================
rem  Запуск llama-server (Slate). Пути и порты подставлены установщиком.
rem  После установки модель можно выбрать в Slate (Модели -> Применить) -
rem  Slate перегенерирует этот bat из настроек (slate.settings.json),
rem  поэтому ручные правки флагов сюда, а не в текст bat: Slate может
rem  перезаписать их. API: http://127.0.0.1:{{PORT}}/v1  Метрики: /metrics
rem  Лог: {{SLATE_HOME}}\logs\server.log
rem  После 20 мин простоя модель выгружается в сон (--sleep-idle-seconds),
rem  сервер остаётся жив и просыпается по первому запросу.
rem ============================================================
"{{ENGINE_EXE}}" ^
  --model "{{MODEL}}" ^
  --ctx-size 8192 ^
  --parallel 1 ^
  --n-gpu-layers 99 ^
  --flash-attn on ^
  --host 127.0.0.1 ^
  --port {{PORT}} ^
  --metrics ^
  --sleep-idle-seconds 1200 ^
  --api-key-file "{{API_KEY_FILE}}" ^
  --cors-origins http://127.0.0.1:{{SLATE_PORT}},http://localhost:{{SLATE_PORT}} ^
  --log-file "{{SLATE_HOME}}\logs\server.log"
