; Установщик Dictum — Inno Setup 6.
;
; Собирается из папки dist\dictum (результат build.ps1). Устанавливается без
; прав администратора в %LOCALAPPDATA%\Programs\Dictum: программа хранит
; настройки, журнал и модели рядом с собой, а в Program Files писать нельзя.
;
; Что важно в этом сценарии:
;   * модели и config.json ставятся с onlyifdoesntexist + uninsneveruninstall —
;     обновление не перезаписывает настройки и не копирует заново 1,7 ГБ весов,
;     а удаление программы не стирает их без вопроса;
;   * автозапуск пишется в тот же HKCU\...\Run\Dictum, который читает и меняет
;     само приложение, поэтому галочка в установщике и в настройках — одно и то же;
;   * AppMutex совпадает с мьютексом демона: установщик попросит закрыть
;     работающую диктовку вместо того, чтобы драться за файлы.
;
; Сборка: packaging\make-installer.ps1

#define AppName "Dictum"
#define AppVersion "0.3.2"
#define AppPublisher "Александр Саидов"
#define AppURL "https://dictum.saidov.dev"
#define AppExe "dictum.exe"
#define SourceDir "..\dist\dictum"
#define DataNote "Модели распознавания и пунктуации (около 1,7 ГБ) ставятся один раз и не перезаписываются при обновлении."

[Setup]
AppId={{3C1F9B24-6A30-4F5B-9E2C-71C0D8A4B6E1}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} — диктовка с распознаванием речи
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Dictum
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
UsePreviousTasks=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=Dictum-{#AppVersion}-setup
SetupIconFile=dictum.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
AppMutex=Local\Dictum.DictationDaemon
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
ShowLanguageDialog=no
InfoAfterFile=quickstart.txt

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[CustomMessages]
russian.CreateDesktopIcon=Создать ярлык на &рабочем столе
russian.Autostart=Запускать {#AppName} при &входе в Windows
russian.LaunchProgram=Запустить {#AppName} сейчас
russian.OpenReadme=Открыть памятку по переносу
russian.ShortcutReadme=Памятка
russian.UninstallShortcut=Удалить {#AppName}
russian.DataQuestion=Удалить настройки, журнал и модели распознавания?%n%nМодели занимают около 1,7 ГБ и нужны только этой программе. Если вы планируете поставить Dictum снова, оставьте их — тогда следующий запуск не будет ждать копирования.
russian.DataKept=Настройки и модели оставлены в папке:%n%1
russian.NeedSpace=Для установки нужно около 0,5 ГБ свободного места, а свободно %1.%n%nПродолжить всё равно? Модели (около 1,7 ГБ) приложение скачает при первом запуске.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "Ярлыки:"; Flags: checkedonce
Name: "autostart"; Description: "{cm:Autostart}"; GroupDescription: "Запуск:"; Flags: checkedonce

[Files]
Source: "{#SourceDir}\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
; Имя памятки по-русски: в [Files] используем маску, чтобы не зависеть от
; того, как компилятор разбирает кириллицу в пути на этапе компиляции.
Source: "{#SourceDir}\README*.txt"; DestDir: "{app}"; Flags: ignoreversion
; Лицензии: MIT на код и полные тексты LGPL-3.0/GPL-3.0 для pynput и pystray.
Source: "{#SourceDir}\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs
; Пользовательские данные: не перезаписываются при обновлении и не удаляются молча.
Source: "{#SourceDir}\data\config.json"; DestDir: "{app}\data"; Flags: onlyifdoesntexist uninsneveruninstall
; Веса в установщик не входят: они лежат отдельным архивом и скачиваются
; приложением при первом запуске (манифест models/v1). Офлайн-вариант — тот же
; архив вручную, установка через «У меня есть архив».

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Comment: "Диктовка в фоне: правый Ctrl, говорите, отпустите"
Name: "{group}\{cm:ShortcutReadme}"; Filename: "{app}\README-перенос.txt"
Name: "{group}\{cm:UninstallShortcut}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
; То же имя значения, что пишет dictum/autostart.py: настройки и установщик видят одно состояние.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Dictum"; ValueData: """{app}\{#AppExe}"" serve"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\README-перенос.txt"; Description: "{cm:OpenReadme}"; Flags: postinstall shellexec skipifsilent unchecked

[UninstallDelete]
Type: files; Name: "{app}\data\dictum.log"
Type: files; Name: "{app}\data\dictum-crash.log"
Type: dirifempty; Name: "{app}\data"

[Code]
function GetFreeGB(const Path: string): Double;
var
  FreeBytes, TotalBytes: Int64;
begin
  Result := 0;
  if GetSpaceOnDisk64(Path, FreeBytes, TotalBytes) then
    Result := FreeBytes / (1024.0 * 1024.0 * 1024.0);
end;

procedure MigrateLegacyConfig;
var
  Legacy, Target: String;
begin
  { До 0.3.0 настройки лежали в %APPDATA%\dictum\config.json, а установка
    кладёт их рядом с программой. Без переноса обновившийся пользователь
    получает чистые настройки: другая горячая клавиша, потерянные профили. }
  Legacy := ExpandConstant('{userappdata}\dictum\config.json');
  Target := ExpandConstant('{app}\data\config.json');
  if FileExists(Legacy) and not FileExists(Target) then
  begin
    ForceDirectories(ExpandConstant('{app}\data'));
    FileCopy(Legacy, Target, False);
  end;
end;

function InitializeSetup(): Boolean;
var
  Free: Double;
  Text: String;
begin
  Result := True;
  Free := GetFreeGB(ExpandConstant('{localappdata}'));
  if (Free > 0) and (Free < 0.6) then
  begin
    Text := FmtMessage(CustomMessage('NeedSpace'), [Format('%.1f ГБ', [Free])]);
    if MsgBox(Text, mbConfirmation, MB_YESNO) = IDNO then
      Result := False;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    MigrateLegacyConfig;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{app}\data');
    if DirExists(DataDir) then
    begin
      { В тихом режиме не спрашиваем и данные не трогаем: молча удалить 1,7 ГБ
        моделей и настройки — худший из возможных исходов. Пусть удаляют руками
        или запускают удаление с окнами. }
      if UninstallSilent then
        Exit;
      if MsgBox(CustomMessage('DataQuestion'), mbConfirmation, MB_YESNO) = IDYES then
        DelTree(DataDir, True, True, True)
      else
        MsgBox(FmtMessage(CustomMessage('DataKept'), [DataDir]), mbInformation, MB_OK);
    end;
  end;
end;
