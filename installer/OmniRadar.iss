; Compile with ISCC /DAppSource=C:\path\to\OmniRadar /DSetupOutput=C:\path\to\dist
; The build must already contain the offline WinUSB helper and its manifest.
#ifndef AppSource
  #define AppSource "..\work\package\OmniRadar"
#endif
#ifndef SetupOutput
  #define SetupOutput "..\work\installer-dist"
#endif
#ifndef AppVersion
  #define AppVersion "2.3.2"
#endif
#ifndef PublicRelease
  #define PublicRelease 0
#endif
#if !FileExists(AddBackslash(AppSource) + "OmniRadar.exe")
  #error "Build the complete native OmniRadar application first."
#endif
#if !FileExists(AddBackslash(AppSource) + "runtime\drivers\winusb\wdi-simple.exe")
  #error "The offline WinUSB helper is missing from the application package."
#endif
#if !FileExists(AddBackslash(AppSource) + "runtime\drivers\winusb\manifest.json")
  #error "The offline WinUSB driver manifest is missing from the application package."
#endif
#if AppVersion == "0.19.0" || AppVersion == "0.19.1" || AppVersion == "0.20.0" || AppVersion == "0.20.1" || AppVersion == "0.21.0" || AppVersion == "0.21.1" || AppVersion == "0.22.0" || AppVersion == "0.22.1" || AppVersion == "0.22.2" || AppVersion == "1.0.0" || AppVersion == "1.1.0" || AppVersion == "2.0.0" || AppVersion == "2.1.0" || AppVersion == "2.2.0" || AppVersion == "2.2.1" || AppVersion == "2.3.0" || AppVersion == "2.3.1" || AppVersion == "2.3.2"
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\xng.exe")
    #error "The pinned xng decoder is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\provenance.json")
    #error "The pinned xng provenance is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\docs\xng\README.md")
    #error "The upstream xng README is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\licences\decoder-components\xng-LICENSE-APACHE.txt")
    #error "The Apache-2.0 xng licence notice is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\licences\decoder-components\xng-LICENSE-MIT.txt")
    #error "The MIT xng licence notice is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\licences\decoder-components\airframes-soapysdr-BSL-1.0.txt")
    #error "The BSL-1.0 SoapySDR notice is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\licences\decoder-components\airframes-soapyrtlsdr-MIT.txt")
    #error "The MIT SoapyRTLSDR notice is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\licences\decoder-components\airframes-rtl-sdr-GPL-2.0-LGPL-2.1.txt")
    #error "The RTL-SDR GPL/LGPL notices are required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\licences\decoder-components\airframes-libusb-LGPL-2.1.txt")
    #error "The libusb LGPL notice is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\licences\decoder-components\COPYING-GPL-2.0.txt")
    #error "The bundled WinUSB RTL-SDR GPL notice is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\soapy\Library\bin\SoapySDR.dll")
    #error "The pinned SoapySDR runtime is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\soapy\Library\lib\SoapySDR\modules0.8\rtlsdrSupport.dll")
    #error "The pinned RTL-SDR Soapy module is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\soapy\Library\lib\SoapySDR\modules0.8\rtlsdrStableSupport.dll")
    #error "The verified stable-key RTL-SDR Soapy module is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\soapy\Library\bin\rtlsdr.dll")
    #error "The pinned RTL-SDR library is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\soapy\Library\bin\libusb-1.0.dll")
    #error "The pinned libusb library is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\soapy\provenance.json")
    #error "The Soapy/RTL runtime provenance is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\decoder\xng\soapy\rtlsdr-stable-provenance.json")
    #error "The stable-key Soapy module provenance is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\source\airframes-soapy-rtl\BUILDING.md")
    #error "The matching Soapy/RTL source and build instructions are required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\source\airframes-soapy-rtl\rtl-sdr-2.0.3.tar.gz")
    #error "The corresponding GPL/LGPL RTL-SDR source is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\source\airframes-soapy-rtl\libusb-1.0.29.tar.bz2")
    #error "The corresponding LGPL libusb source is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\source\airframes-stable-rtlsdr\BUILDING.md")
    #error "The stable-key Soapy module source overlay and build recipe are required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "runtime\source\airframes-stable-rtlsdr\dump1090-source.zip")
    #error "The pinned WinUSB RTL-SDR source archive is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "_internal\VCRUNTIME140.dll")
    #error "App-local Microsoft VC runtime is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "_internal\VCRUNTIME140_1.dll")
    #error "App-local Microsoft VC runtime is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "_internal\MSVCP140.dll")
    #error "App-local Microsoft C++ runtime is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "_internal\MSVCP140_1.dll")
    #error "App-local Microsoft C++ runtime is required for a full Windows installer."
  #endif
  #if !FileExists(AddBackslash(AppSource) + "_internal\MSVCP140_2.dll")
    #error "App-local Microsoft C++ runtime is required for a full Windows installer."
  #endif
#endif

[Setup]
AppId={{3A6F65B8-7F01-4F74-BDF8-18CB7E4CC305}
AppName=OmniRadar
AppVersion={#AppVersion}
AppPublisher=Kieran O'Rourke
DefaultDirName={code:GetInstallDirectory}
DefaultGroupName=OmniRadar
UsePreviousGroup=no
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\OmniRadar.exe
#ifdef AppIcon
SetupIconFile={#AppIcon}
#endif
OutputDir={#SetupOutput}
OutputBaseFilename=OmniRadar-{#AppVersion}-Windows-x64-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
PrivilegesRequired=admin
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
Uninstallable=not IsIsolatedInstall
InfoBeforeFile=Setup-Info.txt

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
#if PublicRelease
Name: fr24sharing; Description: "Install optional Flightradar24 sharing (download from Flightradar24; internet required)"; GroupDescription: "Optional sharing:"; Flags: unchecked
#endif

[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "Install-UsbDriver.ps1"; DestDir: "{app}\setup"; Flags: ignoreversion
Source: "Setup-Info.txt"; DestDir: "{app}\setup"; Flags: ignoreversion
#if PublicRelease
Source: "Install-Feeder.ps1"; DestDir: "{app}\setup"; Flags: ignoreversion
#endif

[Icons]
Name: "{group}\OmniRadar"; Filename: "{app}\OmniRadar.exe"; IconFilename: "{app}\OmniRadar.exe"; AppUserModelID: "OmniRadar"; WorkingDir: "{app}"; Check: not IsIsolatedInstall
Name: "{autodesktop}\OmniRadar"; Filename: "{app}\OmniRadar.exe"; IconFilename: "{app}\OmniRadar.exe"; AppUserModelID: "OmniRadar"; WorkingDir: "{app}"; Check: ShouldCreateDesktopIcon

[Run]
Filename: "{app}\OmniRadar.exe"; Description: "Open OmniRadar"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
var
  DriverSummary: String;
  DriverFailed: Boolean;
  DriverRestart: Boolean;
  FeederSummary: String;
  FeederFailed: Boolean;
  UpgradeLegacy: Boolean;

procedure SHChangeNotify(wEventId: LongInt; uFlags: Cardinal; dwItem1, dwItem2: LongInt);
  external 'SHChangeNotify@shell32.dll stdcall';

function IsIsolatedInstall(): Boolean;
begin
  Result := ExpandConstant('{param:FRWISOLATED|0}') = '1';
end;

function LegacyShortcut(FileName: String): Boolean;
var
  Shell, Shortcut: Variant;
begin
  Result := False;
  if not UpgradeLegacy or not FileExists(FileName) then Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Shortcut := Shell.CreateShortcut(FileName);
    Result := CompareText(Shortcut.TargetPath, ExpandConstant('{app}\FlightRadar24.exe')) = 0;
  except
    Log('Could not confirm the old shortcut target. Leaving it unchanged.');
  end;
end;

procedure RemoveLegacyShortcut(FileName: String);
begin
  if LegacyShortcut(FileName) then DeleteFile(FileName);
end;

function ShouldCreateDesktopIcon(): Boolean;
begin
  Result := (not IsIsolatedInstall) and
    (WizardIsTaskSelected('desktopicon') or FileExists(ExpandConstant('{autodesktop}\OmniRadar.lnk')) or
     LegacyShortcut(ExpandConstant('{autodesktop}\FlightRadar24.lnk')));
end;

function GetInstallDirectory(Param: String): String;
var
  ExistingDirectory: String;
begin
  { Upgrade the earlier per-user portable installation when present. Profiles
    remain in their established directory regardless of application location. }
  ExistingDirectory := ExpandConstant('{localappdata}\Programs\FlightRadar24');
  if FileExists(ExistingDirectory + '\OmniRadar.exe') or FileExists(ExistingDirectory + '\FlightRadar24.exe') then
    Result := ExistingDirectory
  else
    Result := ExpandConstant('{autopf}\OmniRadar');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Parameters: String;
  SummaryFile: String;
  SummaryBytes: AnsiString;
begin
  if CurStep = ssInstall then
    UpgradeLegacy := (not IsIsolatedInstall) and FileExists(ExpandConstant('{app}\FlightRadar24.exe')) and
      FileExists(ExpandConstant('{app}\runtime\decoder\dump1090.exe')) and
      FileExists(ExpandConstant('{app}\setup\Install-UsbDriver.ps1'));
  if CurStep <> ssPostInstall then
    Exit;
  if UpgradeLegacy and FileExists(ExpandConstant('{app}\OmniRadar.exe')) then
  begin
    RemoveLegacyShortcut(ExpandConstant('{autodesktop}\FlightRadar24.lnk'));
    RemoveLegacyShortcut(ExpandConstant('{autoprograms}\FlightRadar24\FlightRadar24.lnk'));
    if not DeleteFile(ExpandConstant('{app}\FlightRadar24.exe')) then
      Log('Old launcher is still in use. Use OmniRadar.exe after restart.');
  end;
  if not IsIsolatedInstall then
    SHChangeNotify($08000000, $0000, 0, 0);
  if ExpandConstant('{param:FRWUPDATE|0}') = '1' then
  begin
    Log('Application update: USB driver provisioning and optional vendor download skipped.');
    Exit;
  end;
  WizardForm.StatusLabel.Caption := 'Checking the USB receiver driver...';
  SummaryFile := ExpandConstant('{tmp}\frw-driver-summary.txt');
  { The execution-policy override applies only to this packaged setup process;
    it does not change machine policy or Windows driver-signature enforcement. }
  Parameters := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{app}\setup\Install-UsbDriver.ps1') + '" -Install -DriverRoot "' +
    ExpandConstant('{app}\runtime\drivers\winusb') + '" -ReportPath "' +
    ExpandConstant('{tmp}\frw-driver-report.json') + '" -SummaryPath "' + SummaryFile + '"';
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
              Parameters, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    DriverFailed := True;
    DriverSummary := 'The application was installed, but Windows could not start USB driver setup.';
  end
  else
  begin
    DriverRestart := ResultCode = 3010;
    DriverFailed := (ResultCode <> 0) and not DriverRestart;
    if LoadStringFromFile(SummaryFile, SummaryBytes) then
      DriverSummary := UTF8Decode(SummaryBytes)
    else if DriverFailed then
      DriverSummary := 'The application was installed. USB driver setup needs attention; reconnect the receiver and run setup again.'
    else
      DriverSummary := 'USB receiver driver checks completed.';
    Log('USB driver setup exit code: ' + IntToStr(ResultCode));
  end;
  Log('USB driver setup summary: ' + DriverSummary);
  if DriverFailed and not WizardSilent then
    MsgBox(DriverSummary, mbInformation, MB_OK);
#if PublicRelease
  if WizardIsTaskSelected('fr24sharing') then
  begin
    WizardForm.StatusLabel.Caption := 'Downloading optional sharing from Flightradar24...';
    SummaryFile := ExpandConstant('{tmp}\frw-feeder-summary.txt');
    Parameters := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
      ExpandConstant('{app}\setup\Install-Feeder.ps1') + '" -InstallDirectory "' +
      ExpandConstant('{app}') + '" -SummaryPath "' + SummaryFile + '"';
    if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
                Parameters, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    begin
      FeederFailed := True;
      FeederSummary := 'Optional sharing could not be installed. Local reception is available; run setup again to retry.';
    end
    else
    begin
      FeederFailed := ResultCode <> 0;
      if LoadStringFromFile(SummaryFile, SummaryBytes) then
        FeederSummary := UTF8Decode(SummaryBytes)
      else if FeederFailed then
        FeederSummary := 'Optional sharing setup failed. Local reception is available; run setup again to retry.'
      else
        FeederSummary := 'Optional Flightradar24 sharing setup completed.';
      Log('Optional sharing setup exit code: ' + IntToStr(ResultCode));
    end;
    Log('Optional sharing setup summary: ' + FeederSummary);
    if FeederFailed and not WizardSilent then
      MsgBox(FeederSummary, mbInformation, MB_OK);
  end;
#endif
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and (DriverSummary <> '') then
    WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 + DriverSummary;
  if (CurPageID = wpFinished) and (FeederSummary <> '') then
    WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 + FeederSummary;
end;

function NeedRestart(): Boolean;
begin
  Result := DriverRestart;
end;

function GetCustomSetupExitCode(): Integer;
begin
  { Automated deployments must not mistake a failed USB setup for success. }
  if DriverFailed then
    Result := 20
  else if FeederFailed then
    Result := 21
  else if DriverRestart then
    Result := 3010
  else
    Result := 0;
end;
