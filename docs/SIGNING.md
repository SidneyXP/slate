# Подпись и notarization релизов (gated pipeline)

Статус на 2026-12: **релизы не подписаны**. DMG для macOS не подписан и не
нотаризован, `Slate-Setup.exe` для Windows не имеет Authenticode-подписи.
В репозитории нет и не должно быть сертификатов: CI-шаги подписи включаются
только при наличии секретов, без них артефакты уходят ровно как раньше.

Почему это не ошибка сборки: неподписанный код работает, но Gatekeeper на
macOS и SmartScreen на Windows показывают предупреждения. Подпись и
notarization — про доверие и отсутствие страшных диалогов, а не про
функциональность.

## Что уже сделано в CI

| Workflow | Триггеры | Что делает |
| --- | --- | --- |
| `.github/workflows/mac.yml` | push, pull_request, workflow_dispatch | portable-тесты, `build-dmg.sh`, unsigned DMG в artifact, **опционально** import Developer ID → `codesign` → `notarytool submit --wait` → `stapler staple` → перезапись artifact подписанным DMG |
| `.github/workflows/windows-release.yml` | workflow_dispatch, теги `v*` | Inno Setup (`ISCC`) → `build-installer.ps1` → **опционально** `signtool sign` → `signtool verify` → artifact `Slate-Windows-Setup` |
| `.github/workflows/tests.yml` | push, pull_request | Windows-тесты; подписи не касается |

Правила gating (структурно проверяются `tests/test_release_signing.py`):

- `if: env.APPLE_CERT_P12 == ''` / `if: env.WINDOWS_CERT_PFX_BASE64 == ''` —
  шаг-notice: секретов нет, публикуется unsigned-артефакт (прежнее поведение).
- `if: env.APPLE_CERT_P12 != ''` (+ пароль) — импорт сертификата и подпись;
  на `pull_request` подпись не запускается вообще.
- notarization: сначала App Store Connect API key (`APPLE_API_KEY_P8` +
  `APPLE_API_KEY_ID` + `APPLE_API_ISSUER`), иначе Apple ID + app-specific
  password (`APPLE_ID` + `APPLE_APP_PASSWORD` + `APPLE_TEAM_ID`).
- Сертификат без пароля, PFX без пароля и «половинные» наборы notary-секретов
  дают явную ошибку/предупреждение, а не молчаливый unsigned-релиз.
- Контекст `secrets` в GitHub Actions недоступен в `if:` шага, поэтому секреты
  пробрасываются в `env` job, а условия проверяют `env.*`. На PR значения
  принудительно пустые (см. «Безопасность»).

`mac`-джоб сначала публикует unsigned DMG (шаг `Upload DMG artifact`), а при
наличии секретов перезаписывает artifact подписанным (`overwrite: true`) и
пересчитывает `.dmg.sha256`: подпись меняет байты. Имя artifact одно —
`Slate-mac-dmg`, внутри всегда ровно та сборка, которую произвёл последний
upload-шаг. DMG подписывается `codesign --deep --options runtime --timestamp`;
сегодня в DMG только скрипты и Python (Mach-O нет), для образа эти флаги —
no-op (Apple относит их к бандлам и Mach-O), поэтому шаг повторяет `codesign`
без них, если образ их не принял.

## Почему unsigned-сборки предупреждают

**macOS / Gatekeeper.** Файлы, скачанные из интернета, получают атрибут
`com.apple.quarantine`. Без подписи Developer ID и тикета notarization
Gatekeeper пишет «разработчик не подтверждён». Начиная с macOS 10.15
распространение вне App Store требует notarization; для DMG тикет
прикрепляется `xcrun stapler staple`. Обход для текущих сборок описан в
`installer/mac/README.md` (правый клик → «Открыть» или
`xattr -dr com.apple.quarantine`).

**Windows / SmartScreen.** Неподписанный `.exe` не имеет издателя: SmartScreen
показывает «Windows protected your PC» / «Unknown publisher», пока репутация
не накопится. Authenticode-подпись (OV/EV) + RFC3161-timestamp дают издателя и
позволяют проверять подпись после истечения сертификата.

## Apple: получение сертификата и ключей

### 1. Apple Developer Program

- Зарегистрировать аккаунт на <https://developer.apple.com/programs/>
  (Individual или Organization), оплатить членство, включить 2FA.
- Developer ID выдают только платным аккаунтам; он нужен для распространения
  вне Mac App Store.
- Для Organization: Account Holder подписывает соглашения, роли — в
  App Store Connect → Users and Access.

### 2. Developer ID Application certificate

1. Keychain Access → Certificate Assistant → *Request a Certificate From a
   Certificate Authority* → сохранить CSR на диск.
2. <https://developer.apple.com/account/resources/certificates> → **+** →
   *Developer ID Application* → загрузить CSR.
3. Скачать `.cer`, открыть (сертификат попадёт в Keychain), убедиться, что
   рядом есть закрытый ключ.
4. Экспортировать сертификат **вместе с ключом** в `DeveloperID.p12` с
   паролем.

### 3. Секреты сертификата macOS

```bash
# macOS: p12 -> base64 (Linux: base64 -w0 DeveloperID.p12 > DeveloperID.p12.b64)
base64 -i DeveloperID.p12 -o DeveloperID.p12.b64

gh secret set APPLE_CERT_P12 < DeveloperID.p12.b64
gh secret set APPLE_CERT_PASSWORD          # интерактивно: пароль .p12
gh secret set APPLE_SIGN_IDENTITY          # опционально, см. ниже
```

`APPLE_SIGN_IDENTITY` можно не задавать: workflow сам берёт первую identity
`Developer ID Application` из импортированного keychain. Явное значение
полезно для воспроизводимости, формат:
`Developer ID Application: Your Name (TEAMID1234)`.

### 4. Notarization через App Store Connect API key (рекомендуется)

1. App Store Connect → Users and Access → Integrations → **App Store Connect
   API** → Team Keys → сгенерировать ключ (роль Developer или Admin).
2. Скачать `AuthKey_XXXXXXXXXX.p8` (второй раз не скачать), запомнить Key ID и
   Issuer ID.

```bash
base64 -i AuthKey_XXXXXXXXXX.p8 -o AuthKey.p8.b64

gh secret set APPLE_API_KEY_P8 < AuthKey.p8.b64   # принимается и сырой PEM
gh secret set APPLE_API_KEY_ID --body "XXXXXXXXXX"
gh secret set APPLE_API_ISSUER --body "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
```

Workflow понимает оба формата `APPLE_API_KEY_P8`: base64 и сырой PEM
(`-----BEGIN PRIVATE KEY-----`).

### 5. Альтернатива: Apple ID + app-specific password

Если API key недоступен:

1. <https://appleid.apple.com> → Sign-In and Security → App-Specific Passwords
   → сгенерировать пароль для CI.
2. Team ID — на <https://developer.apple.com/account> → Membership.

```bash
gh secret set APPLE_ID --body "apple-account@example.com"
gh secret set APPLE_APP_PASSWORD           # интерактивно: app-specific password
gh secret set APPLE_TEAM_ID --body "TEAMID1234"
```

Приоритет в workflow: если полный набор `APPLE_API_KEY_*` задан, используется
он; иначе — полный набор `APPLE_ID`/`APPLE_APP_PASSWORD`/`APPLE_TEAM_ID`.
Если не задан ни один полный набор, DMG всё равно подписывается, но выводится
`::warning::` «signed but not notarized».

## Windows: Authenticode

### Варианты сертификата

- **OV/EV code signing** от публичного CA (DigiCert, Sectigo, SSL.com,
  GlobalSign). OV дешевле, репутация SmartScreen набирается со временем; EV
  обычно на аппаратном токене/HSM.
- **Azure Trusted Signing** (Microsoft) — облачная подпись без экспортируемого
  PFX; удобна для CI. В этом workflow пока **не подключена** (см. ниже).
- **Self-signed** — только для внутренних тестов: SmartScreen/Gatekeeper всё
  равно не доверяют самоподписанному корню.

Для текущего gated-шага нужен экспортируемый `.pfx` с закрытым ключом. Если CA
выдал сертификат на токен/HSM и экспорт невозможен — используйте Azure Trusted
Signing или облачную подпись CA.

### Секреты PFX

```bash
# Linux: base64 -w0 windows-codesign.pfx > windows-codesign.pfx.b64
base64 -i windows-codesign.pfx -o windows-codesign.pfx.b64

gh secret set WINDOWS_CERT_PFX_BASE64 < windows-codesign.pfx.b64
gh secret set WINDOWS_CERT_PASSWORD        # интерактивно: пароль .pfx
```

PowerShell (Windows):

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes('windows-codesign.pfx')) |
  Set-Content -NoNewline windows-codesign.pfx.b64
```

Workflow сам находит `signtool.exe` в Windows Kits, пишет PFX во временный
файл, подписывает `/fd SHA256 /tr http://timestamp.digicert.com /td SHA256`,
проверяет `/pa`, затем удаляет PFX.

### Azure Trusted Signing (альтернатива, будущий шаг)

Если PFX нет, а есть Azure-подписка:

1. Создать Trusted Signing account, пройти identity validation организации,
   создать certificate profile.
2. Дать CI доступ (service principal) и подписывать через `signtool` с
   `/dlib` + metadata JSON или через `trusted-signing-cli`.
3. Секреты вида `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`,
   endpoint/account/profile добавляются отдельным gated-шагом. Текущий
   `windows-release.yml` этот путь не использует, чтобы не смешивать две
   модели аутентификации; PFX-путь остаётся рабочим по умолчанию.

## Проверка подписи

macOS (локально, после скачивания артефакта):

```bash
codesign -dv --verbose=4 Slate-mac-arm64.dmg
codesign --verify --verbose=2 Slate-mac-arm64.dmg
spctl -a -t open --context context:primary-signature -v Slate-mac-arm64.dmg
xcrun stapler validate Slate-mac-arm64.dmg
```

Ожидаемо: `Authority=Developer ID Application: ...`, `Timestamp=...`,
`spctl: accepted`, `stapler validate` без ошибок. Лог notarization при отказе:

```bash
xcrun notarytool log <submission-id> \
  --key AuthKey_XXXXXXXXXX.p8 --key-id XXXXXXXX --issuer <issuer-uuid>
```

Windows:

```powershell
signtool verify /pa /v installer\dist\Slate-Setup.exe
Get-AuthenticodeSignature installer\dist\Slate-Setup.exe | Format-List
```

Ожидаемо: `Successfully verified`, `Status: Valid`, подпись с timestamp.

`Slate-Setup.exe.sha256` и `*.dmg.sha256` в CI считаются **после** подписи:
подпись меняет байты, старый хеш от `build-dmg.sh`/`build-installer.ps1`
невалиден.

## Ротация и отзыв

- **Developer ID**: срок действия ~5 лет (смотрите даты в сертификате).
  Перевыпуск — в developer.apple.com → Certificates; новый `.p12` →
  `gh secret set APPLE_CERT_P12` / `APPLE_CERT_PASSWORD` (и
  `APPLE_SIGN_IDENTITY`, если задан) → перезапуск `mac` workflow.
- **App Store Connect API key**: отозвать в App Store Connect → Integrations;
  выпустить новый, обновить `APPLE_API_KEY_ID` / `APPLE_API_KEY_P8` /
  `APPLE_API_ISSUER`. Старый `.p8` восстановить нельзя — только перевыпуск.
- **App-specific password**: отозвать на appleid.apple.com, сгенерировать
  новый, обновить `APPLE_APP_PASSWORD`.
- **Windows PFX**: сертификаты OV/EV живут 1–3 года. Продление у CA → новый
  `.pfx` → `gh secret set WINDOWS_CERT_PFX_BASE64` /
  `WINDOWS_CERT_PASSWORD`. Отзыв — через CA (CRL/OCSP): SmartScreen-репутация
  сбрасывается, старые подписи перестают считаться доверенными.
- **Отзыв при утечке**: немедленно отозвать сертификат у Apple/CA, заменить
  все связанные секреты (`gh secret set NAME` перезаписывает значение),
  проверить `gh secret list`, прогнать `workflow_dispatch` и проверить
  артефакт командами выше.
- Секреты не выводятся в логи (GitHub маскирует значения); временный keychain
  и PFX удаляются в конце job.

## Безопасность

- Сертификаты и ключи **никогда** не коммитятся: `.gitignore` закрывает
  `*.p12`, `*.pfx`, `*.p8`, `/certs/`.
- GitHub не передаёт секреты workflow из форков. Для PR из ветвей этого же
  репозитория значения `APPLE_*`/`WINDOWS_*` принудительно пустые, а шаги
  подписи дополнительно требуют `github.event_name != 'pull_request'`.
- Рекомендуется environment protection (required reviewers) для release-
  workflow, когда секреты появятся: подпись — привилегированная операция.
- Пароли: `APPLE_CERT_PASSWORD` — пароль `.p12`, `WINDOWS_CERT_PASSWORD` —
  пароль `.pfx`, это разные значения.

## Текущий статус (unsigned) и что будет после секретов

| Секреты | Результат |
| --- | --- |
| нет | unsigned DMG/Setup.exe, artifact как раньше, notice в логе |
| только `APPLE_CERT_P12`/`APPLE_CERT_PASSWORD` | DMG подписан Developer ID, notarization нет, warning + artifact перезаписан |
| + `APPLE_API_KEY_*` или `APPLE_ID`-набор | DMG подписан, нотаризован, `stapler staple`, `spctl`/`stapler validate` в логе |
| `WINDOWS_CERT_PFX_BASE64`/`WINDOWS_CERT_PASSWORD` | Setup.exe подписан `signtool`, проверен `/pa`, SHA256 после подписи |

Пока секретов нет, это ожидаемое состояние: Gatekeeper- и SmartScreen-
предупреждения описаны в `installer/mac/README.md` и в этом файле, а
структурные тесты (`tests/test_release_signing.py`) проверяют, что подпись
всегда остаётся опциональной и не ломает unsigned-путь.