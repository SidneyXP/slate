# Очистка истории git перед публикацией (PREP ONLY)

Статус: подготовлено в Task 11. **Purge и force-push НЕ выполнялись.** Запуск —
только после merge ветки и отдельного подтверждения контроллера и пользователя.

## Зачем

Аудит публичной готовности нашёл в истории два рантайм-артефакта, добавленных
root-коммитом `4be3352`:

- `monitor/slate.out` — лог на 243 КБ, 766 вхождений личного пути;
- `monitor/bench-install.dir` — путь к временному каталогу замера.

Расширенный объём (утверждено пользователем): внутренние заметки не должны
оставаться и в истории публичной репы, поэтому дополнительно вычищаются
`docs/superpowers`, `installer/docs`, `installer/stage` (в HEAD они уже
untracked+ignored, локальные копии на диске сохраняются).

В Task 11d оба файла убраны из HEAD (`git rm`) и закрыты `.gitignore`, но в
истории они остаются. Проверка до очистки:

```powershell
# $needle — личный путь из аудита (в публичный файл не записываем)
$needle = 'C:\Users\' + '<username из аудита>'
git log --all --oneline -S $needle      # сейчас непусто
git log --all --oneline -- monitor/slate.out monitor/bench-install.dir
```

## Инструмент

`scripts/purge-history.ps1` — безопасный помощник:

- по умолчанию только печатает план, ничего не клонирует и не переписывает;
- `-Execute` делает свежий `git clone --mirror` во временный каталог (worktree
  не подключены by construction), бэкап всех refs в bundle, `git filter-repo`
  и проверки;
- `-Push -Yes` добавляется только после отдельного подтверждения и force-push
  переписанного mirror.

Требования: `git`, `git-filter-repo` (`pip install git-filter-repo`; проверка —
`git filter-repo --version`), заморозка push/merge, бэкап и уведомление
участников.

```powershell
# 1. План (безопасно, можно запускать сейчас)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\purge-history.ps1

# 2. После подтверждения: переписать временный mirror и проверить
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\purge-history.ps1 -Execute

# 3. Только после явного одобрения: force-push
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\purge-history.ps1 -Execute -Push -Yes
```

## Ручной эквивалент

```powershell
git clone --mirror https://github.com/SidneyXP/slate.git slate-purge.git
cd slate-purge.git
git bundle create ..\pre-purge.bundle --all
git filter-repo --invert-paths --path monitor/slate.out --path monitor/bench-install.dir --path docs/superpowers --path installer/docs --path installer/stage

# проверки: все три команды должны быть пустыми
git log --all --oneline -- monitor/slate.out monitor/bench-install.dir docs/superpowers installer/docs installer/stage
git rev-list --objects --all | Select-String 'monitor/slate.out|monitor/bench-install.dir|docs/superpowers|installer/docs|installer/stage'
git log --all --oneline -S $needle

# push (filter-repo убирает origin — добавляем заново)
git remote add github https://github.com/SidneyXP/slate.git
git push --force --all github
git push --force --tags github
```

## Что меняется и о чём предупредить

- Переписываются SHA всех коммитов после затронутых; ветки и теги обновляются.
- Открытые PR/MR нужно закрыть или перебазировать; форки и старые клоны
  становятся несовместимыми — участникам нужно переклонировать репозиторий.
- GitHub может ещё какое-то время отдавать старые объекты по прямому SHA и
  кэшировать diff; при необходимости запросите очистку кэша в GitHub Support.
- `scripts/purge-history.ps1` не трогает живой checkout и не удаляет bundle:
  бэкап `pre-purge.bundle` храните до подтверждения успеха.

## Критерии готовности

- `git log --all -- monitor/slate.out monitor/bench-install.dir docs/superpowers installer/docs installer/stage` — пусто;
- `git rev-list --objects --all` не содержит этих путей;
- `git log --all -S $needle` — пусто;
- в HEAD остаются `LICENSE`, `NOTICE` и публичный код; `.gitignore` не даёт
  артефактам вернуться;
- CI зелёный после force-push, рабочее дерево у автора пересоздано из нового
  remote.