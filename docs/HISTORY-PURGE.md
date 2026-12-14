# Очистка истории git перед публикацией (PREP ONLY)

Статус: подготовлено в Task 11, рецепт уточнён после первого прогона.
**Purge и force-push в этой ветке НЕ выполнялись.** Проверочный прогон
контроллера на одноразовом mirror дал чистый результат: 79 коммитов,
refs `main` + `feat/slate-control-plane`, `git log --all -S` = 0,
`git rev-list` по вычищенным путям = 0, `git grep` иглы на обоих refs = 0.
Живой checkout при этом не переписывался. Запуск на рабочем remote — только
после merge ветки и отдельного подтверждения контроллера и пользователя.

## Зачем

Аудит публичной готовности нашёл в истории артефакты, добавленные root-коммитом
`4be3352`:

- `monitor/slate.out` — лог на 243 КБ, 766 вхождений личного пути;
- `monitor/bench-install.dir` — путь к временному каталогу замера;
- `installer/payload/monitor/bench-install.dir` — тот же артефакт в payload-зеркале
  (первый список путей его пропускал, см. ниже).

Расширенный объём (утверждено пользователем): внутренние заметки не должны
оставаться и в истории публичной репы, поэтому дополнительно вычищаются
`docs/superpowers`, `installer/docs`, `installer/stage` (в HEAD они уже
untracked+ignored, локальные копии на диске сохраняются).

В Task 11d артефакты убраны из HEAD (`git rm`) и закрыты `.gitignore`, но в
истории они остаются. Проверка до очистки:

```powershell
# $needle — личный путь из аудита (в публичный файл не записываем)
$needle = 'C:\Users\' + '<username из аудита>'
git log --all --oneline -S $needle      # непусто: старые ревизии тестов
git log --all --oneline -- monitor/slate.out monitor/bench-install.dir installer/payload/monitor/bench-install.dir
```

## Два провала первого прогона

Первый запуск `scripts/purge-history.ps1 -Execute` переписал mirror, но
verification упал — и это правильно: такой mirror нельзя было пускать в push.
Причины:

1. **Пропущен payload-артефакт.** В `$PurgePaths` не было
   `installer/payload/monitor/bench-install.dir`. Путь оставался в истории, и
   `git log --all --` / `git rev-list --objects --all` его находили. Проверка
   падала на `rev-list --objects`, хотя `monitor/bench-install.dir` был вычищен.
2. **`git log -S` матчил старые диффы тестов.** Личный путь встречался не только
   в удаляемых файлах, но и в старых ревизиях `tests/*.py` (до portability-фикса
   Task 11f). Удаление путей такие blob'ы не трогает: файл остаётся в истории,
   диффы остаются. Поэтому `--invert-paths` недостаточно — нужен
   `--replace-text` с литеральным правилом, которое заменяет строку в
   **каждом** blob'е каждой ревизии.

Оба исправления внесены в скрипт: payload-путь добавлен в `$PurgePaths`,
replace-text файл пишется в runtime и передаётся через `--replace-text`.
Verification дополнительно выполняет `git grep -c` иглы на каждом ref.

## Проверенный рецепт

```powershell
# файл правил создаётся в runtime; игла собирается в памяти и никогда не
# хранится литералом в трекаемых файлах
$needle = 'C:\Users\' + '<username из аудита>'
$rule   = 'literal:' + $needle + '==>C:\Users\<redacted>'
[IO.File]::WriteAllText("$work\replace-text.txt", $rule + "`n", [Text.Encoding]::ASCII)

git clone --mirror <repo-url> $work\slate.git
cd $work\slate.git
git bundle create ..\pre-purge.bundle --all
git filter-repo --force --invert-paths `
  --path monitor/slate.out `
  --path monitor/bench-install.dir `
  --path installer/payload/monitor/bench-install.dir `
  --path docs/superpowers --path installer/docs --path installer/stage `
  --replace-text ..\replace-text.txt
```

Правило replace-text — формат git-filter-repo: одна строка
`literal:<find>==>C:\Users\<redacted>`, ASCII, LF. `literal:` обязателен:
в regex-режиме обратные слеши пути пришлось бы экранировать. Замена
`C:\Users\<redacted>` — маркер, по которому видно, что правило применилось.

## Расположение mirror и bundle

Скрипт по умолчанию создаёт `%TEMP%\slate-purge-<guid>\` и кладёт туда:

- `slate.git` — свежий `git clone --mirror` (worktree не подключены);
- `pre-purge.bundle` — бэкап **всех** refs до переписывания;
- `replace-text.txt` — правило замены, собранное в runtime.

Контроллер выполнял проверочный прогон в
`%TEMP%\opencode\slate-purge2\slate.git` (тот же паттерн). Bundle —
единственный бэкап: не удаляйте каталог до подтверждения успеха и не
переиспользуйте его для повторного прогона (скрипт откажется работать с
существующим `slate.git`).

## Инструмент

`scripts/purge-history.ps1` — безопасный помощник:

- по умолчанию только печатает план, ничего не клонирует и не переписывает;
- `-Execute` делает свежий `git clone --mirror` во временный каталог, bundle
  всех refs, пишет replace-text файл, запускает `git filter-repo` и проверки;
- `-Push -Yes` добавляется только после отдельного подтверждения и force-push
  переписанного mirror.

Переписывание локального checkout и force-push — **отдельные утверждаемые
шаги**, они не входят ни в план по умолчанию, ни в `-Execute`:

1. переписать mirror и проверить его (`-Execute`);
2. force-push mirror (`-Execute -Push -Yes`) — только после явного одобрения;
3. привести локальный checkout к новому remote отдельно (переклонировать),
   после успешного force-push; скрипт локальный checkout не трогает.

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

## Проверки (все должны быть пустыми)

```powershell
$needle = 'C:\Users\' + '<username из аудита>'
git log --all --oneline -S $needle
git log --all --oneline -- monitor/slate.out monitor/bench-install.dir installer/payload/monitor/bench-install.dir docs/superpowers installer/docs installer/stage
git rev-list --objects --all | Select-String 'monitor/slate.out|monitor/bench-install.dir|docs/superpowers|installer/docs|installer/stage'
foreach ($ref in git for-each-ref --format='%(refname)') {
  git grep -c -F -e $needle $ref    # 0 совпадений на каждом ref
}
```

`git grep -c` по каждому ref — прямая проверка, что в дереве каждого ref не
осталось иглы; `git log -S` дополнительно проверяет диффы, то есть старые
ревизии, а не только верхушки веток. Именно `git log -S` ловил старые тесты в
первом прогоне — одной проверки путей недостаточно.

## Что меняется и о чём предупредить

- Переписываются SHA всех коммитов после затронутых; ветки и теги обновляются.
- Открытые PR/MR нужно закрыть или перебазировать; форки и старые клоны
  становятся несовместимыми — участникам нужно переклонировать репозиторий.
- GitHub может ещё какое-то время отдавать старые объекты по прямому SHA и
  кэшировать diff; при необходимости запросите очистку кэша в GitHub Support.
- `scripts/purge-history.ps1` не трогает живой checkout и не удаляет bundle:
  бэкап `pre-purge.bundle` храните до подтверждения успеха.
- `--replace-text` меняет содержимое blob'ов, но не сообщения коммитов; рецепт
  проверяет blob'ы (`git grep`) и диффы (`git log -S`). Если в сообщениях
  коммитов есть личные данные, это отдельный объём и отдельное решение.

## Критерии готовности

- `git log --all -- monitor/slate.out monitor/bench-install.dir installer/payload/monitor/bench-install.dir docs/superpowers installer/docs installer/stage` — пусто;
- `git rev-list --objects --all` не содержит этих путей;
- `git log --all -S $needle` — пусто;
- `git grep -c -F -e $needle <ref>` — 0 на каждом ref;
- в HEAD остаются `LICENSE`, `NOTICE` и публичный код; `.gitignore` не даёт
  артефактам вернуться;
- CI зелёный после force-push, рабочее дерево у автора пересоздано из нового
  remote.