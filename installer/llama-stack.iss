; llama-stack.iss - мастер установки Llama Stack (трей + Slate) для Windows.
;
; Собирается ISCC.exe (Inno Setup 6). Результат: dist\LlamaStack-Setup.exe -
; обычный установщик с окнами: приветствие, папка, задачи, порты, прогресс,
; готово; запись в «Приложения и возможности» и деинсталлятор.
;
; Что ставит: оболочку поверх готовой папки C:\llama (трей, Slate-скрипты,
; порты, api.key, ярлыки, автозапуск). Бинарники llama.cpp и модели не трогает.
;
; Сборка:  powershell -File installer\build-installer.ps1
; Тихая установка:  LlamaStack-Setup.exe /VERYSILENT /SLATEPORT=8090 /ENGINEPORT=8082

#define AppName "Llama Stack"
#define AppVersion "1.3.0"
#define AppPublisher "Slate / llama.cpp"

[Setup]
AppId={{6A1F4C2E-8D3B-4E77-9A21-5C0B7D9E4F31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName=C:\llama
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=LlamaStack-Setup
LicenseFile=..\LICENSE
SetupIconFile=payload\llama-tray.ico
UninstallDisplayIcon={app}\llama-tray.ico
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
AllowNoIcons=yes
ShowLanguageDialog=auto
VersionInfoVersion=1.3.0.0
VersionInfoDescription={#AppName} setup

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Запускать Llama Stack при входе в Windows"; GroupDescription: "Автозапуск:"; Flags: unchecked
Name: "launch"; Description: "Запустить Llama Stack после установки"; GroupDescription: "После установки:"; Flags: checkedonce
Name: "cpu"; Description: "Использовать CPU-сборку llama.cpp (без NVIDIA/CUDA)"; GroupDescription: "Движок:"; Flags: unchecked
Name: "strata"; Description: "Установить Strata (опциональный провайдер моделей, ~скачивается с GitHub)"; GroupDescription: "Компоненты:"; Flags: unchecked

[Files]
; payload уходит во временную папку: ядро копирует его с бэкапами и прописывает порты
Source: "payload\llama-tray.py"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "payload\llama-tray.vbs"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "payload\llama-tray.ico"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "payload\stack-up.ps1"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "payload\slate-restart.ps1"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "payload\fetch-runtime.ps1"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "payload\start-engine.bat.tpl"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "payload\slate-run.bat.tpl"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "payload\uninstall.ps1"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "pins.json"; DestDir: "{tmp}\llamapayload"; Flags: deleteafterinstall
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\NOTICE"; DestDir: "{app}"; Flags: ignoreversion
Source: "install-core.ps1"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "stop-tray.ps1"; DestDir: "{app}\installer"; Flags: ignoreversion
; CLI-установщик остаётся в папке: им можно повторить настройку без мастера
Source: "install.ps1"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "uninstall.ps1"; DestDir: "{app}\installer"; Flags: ignoreversion
; последняя копия Slate со всеми правками (бэкенд + web\) - во временный payload:
; install-core.ps1 копирует её в {app}\monitor с бэкапами, без runtime-state,
; и прописывает выбранные порты (напрямую в {app} класть нельзя - минует ядро)
Source: "payload\monitor\*"; DestDir: "{tmp}\llamapayload\monitor"; Flags: deleteafterinstall recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Llama Stack"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\llama-tray.vbs"""; IconFilename: "{app}\llama-tray.ico"; Comment: "Трей: llama-server и Slate"
Name: "{autodesktop}\Llama Stack"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\llama-tray.vbs"""; IconFilename: "{app}\llama-tray.ico"; Tasks: desktopicon

[Run]
Filename: "{sys}\wscript.exe"; Parameters: """{app}\llama-tray.vbs"""; \
  Description: "Запустить Llama Stack (трей, движок и Slate)"; Flags: postinstall nowait runhidden; Tasks: launch

Filename: "http://127.0.0.1:{code:GetSlatePort}/setup"; \
  Description: "Открыть настройку Slate"; Flags: postinstall shellexec nowait unchecked

[UninstallRun]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; \
  Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installer\uninstall.ps1"" -InstallDir ""{app}"""; \
  Flags: runhidden waituntilterminated; RunOnceId: "UninstallSlate"

[UninstallDelete]
; файлы, которые кладёт не Inno, а ядро установки (поэтому их нет в логе установки)
Type: files; Name: "{app}\llama-tray.py"
Type: files; Name: "{app}\llama-tray.vbs"
Type: files; Name: "{app}\llama-tray.ico"
Type: files; Name: "{app}\stack-up.ps1"
Type: files; Name: "{app}\python.path"
Type: files; Name: "{userstartup}\llama-tray.vbs"
Type: filesandordirs; Name: "{app}\logs"
Type: filesandordirs; Name: "{app}\engines"
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\installer"
; monitor кладёт install-core (не Inno): удаляем только поставленный код.
; Runtime-state (slate.settings.json, model-settings.json, slate.state.json,
; models-preset.ini, provider.json, router-engine.bat, api.key, логи/вывод,
; бэкапы .<дата-время>) переживает деинсталляцию - зеркало excludeNames/
; excludeExt install-core.ps1; каталог остаётся, если в нём есть state.
Type: files; Name: "{app}\monitor\*.py"
Type: files; Name: "{app}\monitor\*.pyw"
Type: files; Name: "{app}\monitor\*.ps1"
Type: files; Name: "{app}\monitor\slate-run.bat"
Type: files; Name: "{app}\monitor\README.md"
Type: filesandordirs; Name: "{app}\monitor\web"
Type: dirifempty; Name: "{app}\monitor"
Type: dirifempty; Name: "{app}"

[Code]
var
  PortsPage: TInputQueryWizardPage;

{ ------------------------------------------------------------------ порты }
{ Порт занят ЧУЖИМ процессом? Свои (llama-server из <app>\bin, python со slate.py
  или llama-tray.py) считаются свободными - иначе мастер предлагал бы сменить порт
  при каждом пересчёте поверх работающего стека. }
function PortBusy(Port: Integer; AppDir: String): Boolean;
var
  Code: Integer;
  Cmd: String;
begin
  Cmd := '-NoProfile -NonInteractive -Command "$c=Get-NetTCPConnection -State Listen -LocalPort ' +
    IntToStr(Port) + ' -ErrorAction SilentlyContinue | Select-Object -First 1; ' +
    'if (-not $c) { exit 0 }; ' +
    '$p=Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue; ' +
    'if ($p -and $p.ProcessName -like ''llama-server*'' -and $p.Path -like ''' + AppDir + '\bin\*'') { exit 0 }; ' +
    '$cl=(Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -eq $c.OwningProcess }).CommandLine; ' +
    'if ($cl -like ''*slate.py*'' -or $cl -like ''*llama-tray.py*'') { exit 0 }; ' +
    'exit 1"';
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Cmd, '',
       SW_HIDE, ewWaitUntilTerminated, Code);
  Result := (Code = 1);
end;

function FindFreePort(From: Integer): Integer;
begin
  Result := From;
  while (Result < 65535) and PortBusy(Result, ExpandConstant('{app}')) do Result := Result + 1;
end;

function GetSlatePort(Param: String): String;
begin
  Result := Trim(PortsPage.Values[0]);
end;

function GetEnginePort(Param: String): String;
begin
  Result := Trim(PortsPage.Values[1]);
end;

function AutostartFlag(Param: String): String;
begin
  if WizardIsTaskSelected('autostart') then
    Result := '-WithAutostart'
  else
    Result := '';
end;

{ Strata - опциональный компонент: задача мастера -> -Components для install-core }
function ComponentsParam(Param: String): String;
begin
  Result := 'llama,python';
  if WizardIsTaskSelected('strata') then
    Result := Result + ',strata';
end;

procedure InitializeWizard;
begin
  PortsPage := CreateInputQueryPage(wpSelectTasks,
    'Порты', 'На каких портах работать Slate и движку',
    'Slate - панель в браузере, движок - llama-server. Если порт занят другой программой, ' +
    'мастер предложит свободный: чужой процесс он не останавливает.');
  PortsPage.Add('Порт Slate (панель):', False);
  PortsPage.Add('Порт движка (llama-server):', False);
  PortsPage.Values[0] := ExpandConstant('{param:SLATEPORT|8090}');
  PortsPage.Values[1] := ExpandConstant('{param:ENGINEPORT|8082}');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  S, E: Integer;
begin
  Result := True;
  if CurPageID <> PortsPage.ID then Exit;

  S := StrToIntDef(Trim(PortsPage.Values[0]), 0);
  E := StrToIntDef(Trim(PortsPage.Values[1]), 0);
  if (S < 1) or (S > 65535) or (E < 1) or (E > 65535) then begin
    MsgBox('Порты должны быть числами от 1 до 65535.', mbError, MB_OK);
    Result := False; Exit;
  end;
  if S = E then begin
    MsgBox('Slate и движок не могут слушать один и тот же порт.', mbError, MB_OK);
    Result := False; Exit;
  end;

  if PortBusy(S, ExpandConstant('{app}')) then
    if MsgBox('Порт ' + IntToStr(S) + ' уже занят другой программой.' + #13#10 +
              'Взять свободный ' + IntToStr(FindFreePort(S + 1)) + '?', mbConfirmation, MB_YESNO) = IDYES then
      PortsPage.Values[0] := IntToStr(FindFreePort(S + 1))
    else begin Result := False; Exit; end;

  if PortBusy(E, ExpandConstant('{app}')) then
    if MsgBox('Порт ' + IntToStr(E) + ' уже занят другой программой.' + #13#10 +
              'Взять свободный ' + IntToStr(FindFreePort(E + 1)) + '?', mbConfirmation, MB_YESNO) = IDYES then
      PortsPage.Values[1] := IntToStr(FindFreePort(E + 1))
    else begin Result := False; Exit; end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + NewLine +
    'Порты:' + NewLine + Space + 'Slate: ' + GetSlatePort('') + NewLine +
    Space + 'Движок: ' + GetEnginePort('') + NewLine + NewLine + MemoTasksInfo;
end;

{ --------------------------------------------- настройка: Python, ключ, порты }
procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
  Cmd: String;
begin
  if CurStep <> ssPostInstall then Exit;

  WizardForm.StatusLabel.Caption := 'Настраиваю Python, ключ доступа и порты…';
  Cmd := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\installer\install-core.ps1') + '"' +
         ' -InstallDir "' + ExpandConstant('{app}') + '"' +
         ' -PayloadDir "' + ExpandConstant('{tmp}\llamapayload') + '"' +
         ' -PinsPath "' + ExpandConstant('{tmp}\llamapayload\pins.json') + '"' +
         ' -SlatePort ' + GetSlatePort('') +
         ' -EnginePort ' + GetEnginePort('') +
         ' -Components ' + ComponentsParam('') + ' ' + AutostartFlag('');
  if WizardIsTaskSelected('cpu') then Cmd := Cmd + ' -Cpu';
  if (not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Cmd, '',
               SW_HIDE, ewWaitUntilTerminated, Code)) or (Code <> 0) then
    MsgBox('Настройка не завершилась (код ' + IntToStr(Code) + ').' + #13#10 + #13#10 +
           'Подробности: ' + ExpandConstant('{app}') + '\logs\install-result.json' + #13#10 +
           'Файлы уже скопированы - можно повторить: ' + ExpandConstant('{app}') + '\installer\install.ps1',
           mbError, MB_OK);
end;
