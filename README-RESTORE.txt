# Восстановление на другом ПК

1. Распаковать архив в C:\llama (создать папку, если нет).
   Получится C:\llama\monitor, C:\llama\installer, файлы в корне C:\llama и tests\.
2. Модель и bin не входят: положить llama-server.exe в C:\llama\bin и GGUF в C:\llama\models.
3. api.key создать самому: C:\llama\api.key (одна строка с ключом) - в архив не входит намеренно.
4. Установить Python 3.12+, затем: pip install --user pystray pillow psutil pynvml nvidia-ml-py
5. Проверка: python C:\llama\monitor\smoke_pages.py (после запуска Slate), python C:\llama\tests\test_recommend.py
6. Установщик: C:\llama\installer\install.bat (см. installer\README.md).
7. Тесты берут корень репозитория из своего расположения; локальные модели и
   start-engine.bat подхватываются, если лежат в корне, иначе тесты используют
   временные файлы или пропускаются.
8. Контрольные суммы релизных архивов публикуются в release notes.