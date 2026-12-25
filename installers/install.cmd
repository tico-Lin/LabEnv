@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "SELF=%~f0"
rem LabEnv bootstrap installer for Windows. No MSI, no preinstalled Python, no admin rights.
rem Options: /Y  /CLI  /GUI  /DIR path  /WHEEL file  /VERSION x.y.z  /OFFLINE  /NOSHORTCUT  /NOPATH
rem Env:     LABENV_INSTALL_VERSION  LABENV_INSTALL_WHEEL  LABENV_INSTALL_REPO  LABENV_GITHUB_TOKEN
rem Note:    install paths containing an exclamation mark are not supported.

set "ASSUME_YES=0"
set "FORCE_CONSOLE=0"
set "MODE="
set "OFFLINE=0"
set "DO_SHORTCUT="
set "DO_PATH="
set "INSTALL_DIR="
set "LE_REPO=tico-Lin/LabEnv"
if defined LABENV_INSTALL_REPO set "LE_REPO=%LABENV_INSTALL_REPO%"
set "LE_VERSION="
if defined LABENV_INSTALL_VERSION set "LE_VERSION=%LABENV_INSTALL_VERSION%"
set "WHEEL="
if defined LABENV_INSTALL_WHEEL set "WHEEL=%LABENV_INSTALL_WHEEL%"

:parse
if "%~1"=="" goto :parsed
if /i "%~1"=="/Y" set "ASSUME_YES=1"
if /i "%~1"=="/CONSOLE" set "FORCE_CONSOLE=1"
if /i "%~1"=="/CLI" set "MODE=cli"
if /i "%~1"=="/GUI" set "MODE=gui"
if /i "%~1"=="/OFFLINE" set "OFFLINE=1"
if /i "%~1"=="/NOSHORTCUT" set "DO_SHORTCUT=n"
if /i "%~1"=="/NOPATH" set "DO_PATH=n"
if /i "%~1"=="/DIR" (set "INSTALL_DIR=%~2" & shift /1 & shift /1 & goto :parse)
if /i "%~1"=="/WHEEL" (set "WHEEL=%~2" & shift /1 & shift /1 & goto :parse)
if /i "%~1"=="/VERSION" (set "LE_VERSION=%~2" & shift /1 & shift /1 & goto :parse)
shift /1
goto :parse
:parsed

set "DEFAULT_DIR=%LOCALAPPDATA%\LabEnv"
if not defined INSTALL_DIR set "INSTALL_DIR=%DEFAULT_DIR%"

set "USE_GUI_WIZARD=1"
if "%ASSUME_YES%"=="1" set "USE_GUI_WIZARD=0"
if "%FORCE_CONSOLE%"=="1" set "USE_GUI_WIZARD=0"
if "%OFFLINE%"=="1" set "USE_GUI_WIZARD=0"
if defined WHEEL set "USE_GUI_WIZARD=0"
if "%USE_GUI_WIZARD%"=="1" (
  set "LE_SELF=!SELF!"
  set "WIZ_PS1=%TEMP%\labenv-wizard-%RANDOM%-%RANDOM%.ps1"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$lines=Get-Content -LiteralPath $env:LE_SELF -Encoding UTF8 | Where-Object { $_.StartsWith('::WIZ::') } | ForEach-Object { $_.Substring(7) }; if(-not $lines){ exit 99 }; [IO.File]::WriteAllText($env:WIZ_PS1, ($lines -join [Environment]::NewLine), (New-Object Text.UTF8Encoding $false))"
  if not errorlevel 1 (
    powershell -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "!WIZ_PS1!" -Installer "!SELF!"
    set "WIZ_RC=!ERRORLEVEL!"
    del /q "!WIZ_PS1!" >nul 2>&1
    if not "!WIZ_RC!"=="99" exit /b !WIZ_RC!
  )
)

rem ------------------------------------------------------------ Step 1: inventory
echo.
echo == Step 1/4: Inventory ==
set "UV_BIN="
set "S_UV=missing"
if defined LABENV_UV_BIN if exist "%LABENV_UV_BIN%" set "UV_BIN=%LABENV_UV_BIN%"
if not defined UV_BIN (
  where uv >nul 2>&1
  if not errorlevel 1 (
    for /f "delims=" %%I in ('where uv') do if not defined UV_BIN set "UV_BIN=%%I"
  )
)
if not defined UV_BIN if exist "%INSTALL_DIR%\tools\uv\uv.exe" set "UV_BIN=%INSTALL_DIR%\tools\uv\uv.exe"
if defined UV_BIN set "S_UV=found"

set "S_PY=missing (uv will fetch its own)"
py -3.12 --version >nul 2>&1
if not errorlevel 1 set "S_PY=found (py launcher)"
if "!S_PY:~0,5!"=="missi" (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)" >nul 2>&1
  if not errorlevel 1 set "S_PY=found (python)"
)

set "S_LE=not installed"
if exist "%INSTALL_DIR%\manager_active_slot.json" set "S_LE=installed (will be replaced, data kept)"

set "S_NET=offline"
if "%OFFLINE%"=="0" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "try{[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri https://github.com -Method Head -UseBasicParsing -TimeoutSec 6 | Out-Null; exit 0}catch{exit 1}" >nul 2>&1
  if not errorlevel 1 set "S_NET=reachable"
)
if defined WHEEL set "S_NET=not required (local wheel)"

echo   uv               : !S_UV!
echo   Python 3.12+     : !S_PY!
echo   LabEnv           : !S_LE!
echo   Network          : !S_NET!

rem ------------------------------------------------------------ Step 2: setup
echo.
echo == Step 2/4: Setup ==
echo Default install folder: %INSTALL_DIR%
call :ask "Open a folder picker to choose another location? (y/n)" "n" PICK
if /i "!PICK!"=="y" (
  set "PICKED="
  set "PS_CMD=Add-Type -AssemblyName System.Windows.Forms; [Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $o=New-Object System.Windows.Forms.Form; $o.TopMost=$true; $o.ShowInTaskbar=$false; $o.Opacity=0; $o.StartPosition='CenterScreen'; $o.Show(); $d=New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description='Select the parent folder for LabEnv'; if($d.ShowDialog($o) -eq 'OK'){ Write-Output $d.SelectedPath }; $o.Dispose()"
  for /f "usebackq delims=" %%P in (`powershell -NoProfile -ExecutionPolicy Bypass -STA -Command "!PS_CMD!" 2^>nul`) do set "PICKED=%%P"
  if defined PICKED (
    set "INSTALL_DIR=!PICKED!\LabEnv"
    echo Selected: !INSTALL_DIR!
  ) else (
    echo No folder selected; type a path or press Enter for the default.
    call :ask "Install folder" "!INSTALL_DIR!" INSTALL_DIR
  )
) else (
  call :ask "Install folder" "!INSTALL_DIR!" INSTALL_DIR
)
if not defined MODE (
  call :ask "Install the desktop GUI? (y = GUI + CLI, n = CLI only)" "y" WANT_GUI
  if /i "!WANT_GUI!"=="n" (set "MODE=cli") else (set "MODE=gui")
)
if not defined DO_SHORTCUT (
  if "!MODE!"=="gui" (
    call :ask "Create Desktop and Start-menu shortcuts (no console window)? (y/n)" "y" DO_SHORTCUT
  ) else (set "DO_SHORTCUT=n")
)
if not defined DO_PATH call :ask "Add the labenv command to your user PATH? (y/n)" "y" DO_PATH
echo   folder=!INSTALL_DIR!  mode=!MODE!  shortcuts=!DO_SHORTCUT!  path=!DO_PATH!

rem ------------------------------------------------------------ Step 3: isolated build
echo.
echo == Step 3/4: Isolated build ==
for %%D in ("tools\uv" "slots" "python" "launcher" "bin" "downloads") do mkdir "!INSTALL_DIR!\%%~D" 2>nul
set "LE_DIR=!INSTALL_DIR!"
if "%OFFLINE%"=="0" set "UV_PYTHON_INSTALL_DIR=!INSTALL_DIR!\python"
set "UV_NO_CONFIG=1"

if not defined UV_BIN (
  if "%OFFLINE%"=="1" (echo ERROR: uv is missing and /OFFLINE was requested.& exit /b 1)
  echo   downloading standalone uv
  set "LE_UVDIR=!INSTALL_DIR!\tools\uv"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $a='x86_64'; if($env:PROCESSOR_ARCHITECTURE -eq 'ARM64'){$a='aarch64'}; $n='uv-'+$a+'-pc-windows-msvc.zip'; $u='https://github.com/astral-sh/uv/releases/latest/download/'+$n; $t=Join-Path $env:TEMP ('labenv-uv-'+[guid]::NewGuid().ToString('N')); New-Item -ItemType Directory -Path $t | Out-Null; Invoke-WebRequest -Uri $u -OutFile ($t+'\'+$n) -UseBasicParsing; try{ $s=(Invoke-WebRequest -Uri ($u+'.sha256') -UseBasicParsing).Content; if($s -is [byte[]]){$s=[Text.Encoding]::ASCII.GetString($s)}; $want=($s.ToString().Trim().Split(' ')[0]).ToLower(); $got=(Get-FileHash ($t+'\'+$n) -Algorithm SHA256).Hash.ToLower(); if($want -ne $got){ throw 'uv checksum mismatch' } }catch{ if($_.Exception.Message -match 'mismatch'){ exit 3 } }; Expand-Archive -Path ($t+'\'+$n) -DestinationPath $env:LE_UVDIR -Force; Remove-Item -Recurse -Force $t"
  if errorlevel 1 (echo ERROR: could not obtain uv.& exit /b 1)
  set "UV_BIN=!INSTALL_DIR!\tools\uv\uv.exe"
)

set "UV_OFF="
if "%OFFLINE%"=="1" set "UV_OFF=--offline"
set "SLOT=!INSTALL_DIR!\slots\slot_a"
if exist "!SLOT!" (
  echo   replacing existing slot_a
  rmdir /s /q "!SLOT!"
)
"!UV_BIN!" !UV_OFF! venv --python 3.12 "!SLOT!" >nul
if errorlevel 1 (echo ERROR: could not create slot_a.& exit /b 1)
echo   slot_a created with managed Python 3.12

if not defined WHEEL (
  if "%OFFLINE%"=="1" (echo ERROR: no /WHEEL given and /OFFLINE was requested.& exit /b 1)
  set "LE_VERSION=!LE_VERSION!"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $h=@{}; if($env:LABENV_GITHUB_TOKEN){$h['Authorization']='Bearer '+$env:LABENV_GITHUB_TOKEN}; $api='https://api.github.com/repos/'+$env:LE_REPO+'/releases/'; if($env:LE_VERSION){$u=$api+'tags/v'+$env:LE_VERSION.TrimStart('v')}else{$u=$api+'latest'}; $r=Invoke-RestMethod -Uri $u -Headers $h; $tag=$r.tag_name; $ver=$tag.TrimStart('v'); $dl='https://github.com/'+$env:LE_REPO+'/releases/download/'+$tag; $w='labenv-'+$ver+'-py3-none-any.whl'; $d=$env:LE_DIR+'\downloads'; Invoke-WebRequest -Uri ($dl+'/'+$w) -Headers $h -OutFile ($d+'\'+$w) -UseBasicParsing; Invoke-WebRequest -Uri ($dl+'/checksums.txt') -Headers $h -OutFile ($d+'\checksums.txt') -UseBasicParsing; $line=Get-Content ($d+'\checksums.txt') | Where-Object { $_ -match ('[ *]'+[regex]::Escape($w)+'$') } | Select-Object -First 1; if(-not $line){ Write-Host 'checksums.txt has no entry for the wheel'; exit 4 }; $want=$line.Split(' ')[0].ToLower(); $got=(Get-FileHash ($d+'\'+$w) -Algorithm SHA256).Hash.ToLower(); if($want -ne $got){ Write-Host 'SHA-256 mismatch'; exit 3 }; Write-Host ('verified SHA-256 of '+$w); [IO.File]::WriteAllText(($d+'\wheel_path.txt'), ($d+'\'+$w), (New-Object Text.UTF8Encoding $false))"
  if errorlevel 1 (echo ERROR: release download or verification failed.& exit /b 1)
  set /p WHEEL=<"!INSTALL_DIR!\downloads\wheel_path.txt"
)
if not exist "!WHEEL!" (echo ERROR: wheel not found: !WHEEL!& exit /b 1)

set "PY=!SLOT!\Scripts\python.exe"
if "!MODE!"=="gui" (set "SPEC=!WHEEL![gui]") else (set "SPEC=!WHEEL!")
"!UV_BIN!" !UV_OFF! pip install --python "!PY!" "!SPEC!" >nul
if errorlevel 1 (echo ERROR: package installation failed.& exit /b 1)
"!PY!" -c "import labenv, sys; open(sys.argv[1], 'w', encoding='utf-8').write(labenv.__version__)" "!INSTALL_DIR!\ver.txt"
set /p INST_VER=<"!INSTALL_DIR!\ver.txt"
del "!INSTALL_DIR!\ver.txt" >nul 2>&1
echo   installed LabEnv !INST_VER! into slot_a

"!PY!" -c "import labenv.core.launcher as m, shutil, sys; shutil.copy(m.__file__, sys.argv[1])" "!INSTALL_DIR!\launcher\launcher.py"

set "BASE_HOME="
"!PY!" -c "import pathlib, sys; txt=pathlib.Path(sys.argv[1]).read_text(encoding='utf-8', errors='replace'); val=''; [val:=l.split('=',1)[1].strip() for l in txt.splitlines() if l.strip().lower().startswith('home') and '=' in l]; pathlib.Path(sys.argv[2]).write_text(val, encoding='utf-8')" "!SLOT!\pyvenv.cfg" "!INSTALL_DIR!\home.txt"
set /p BASE_HOME=<"!INSTALL_DIR!\home.txt"
del "!INSTALL_DIR!\home.txt" >nul 2>&1
if not defined BASE_HOME set "BASE_HOME=!SLOT!\Scripts"
if not exist "!BASE_HOME!\python.exe" set "BASE_HOME=!SLOT!\Scripts"
set "LE_BASEHOME=!BASE_HOME!"

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')"`) do set "NOW=%%D"
(
  echo {
  echo   "schema_version": 1,
  echo   "active_slot": "slot_a",
  echo   "active_version": "!INST_VER!",
  echo   "previous_slot": null,
  echo   "previous_version": null,
  echo   "updated_at": "!NOW!"
  echo }
) > "!INSTALL_DIR!\manager_active_slot.json.tmp"
move /y "!INSTALL_DIR!\manager_active_slot.json.tmp" "!INSTALL_DIR!\manager_active_slot.json" >nul

(
  echo @echo off
  echo "!BASE_HOME!\python.exe" "!INSTALL_DIR!\launcher\launcher.py" cli %%*
) > "!INSTALL_DIR!\bin\labenv.cmd"
if "!MODE!"=="gui" (
  (
    echo @echo off
    echo start "" "!BASE_HOME!\pythonw.exe" "!INSTALL_DIR!\launcher\launcher.py" gui %%*
  ) > "!INSTALL_DIR!\bin\labenv-gui.cmd"
)

type nul > "!INSTALL_DIR!\install_manifest.txt"
if /i "!DO_SHORTCUT!"=="y" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$w=New-Object -ComObject WScript.Shell; $q=[char]34; $sm=Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\LabEnv'; New-Item -ItemType Directory -Force -Path $sm | Out-Null; $mf=$env:LE_DIR+'\install_manifest.txt'; $targets=@((Join-Path ([Environment]::GetFolderPath('Desktop')) 'LabEnv.lnk'), (Join-Path $sm 'LabEnv.lnk')); foreach($t in $targets){ $l=$w.CreateShortcut($t); $l.TargetPath=(Join-Path $env:LE_BASEHOME 'pythonw.exe'); $l.Arguments=$q+$env:LE_DIR+'\launcher\launcher.py'+$q+' gui'; $l.WorkingDirectory=$env:LE_DIR; $l.Description='LabEnv'; $l.Save(); Add-Content -Path $mf -Value $t -Encoding UTF8 }; Add-Content -Path $mf -Value $sm -Encoding UTF8"
  if errorlevel 1 (echo   warning: shortcut creation failed) else (echo   shortcuts created)
)
if /i "!DO_PATH!"=="y" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$b=$env:LE_DIR+'\bin'; $p=[Environment]::GetEnvironmentVariable('Path','User'); if(-not $p){$p=''}; $parts=@($p.Split(';') | Where-Object { $_ }); if($parts -notcontains $b){ [Environment]::SetEnvironmentVariable('Path', (($parts + $b) -join ';'), 'User') }"
  echo   user PATH updated; open a new terminal to use labenv
)

rem ------------------------------------------------------------ Step 4: uninstaller
echo.
echo == Step 4/4: Uninstaller ==
if exist "!INSTALL_DIR!\uninstall.cmd" del "!INSTALL_DIR!\uninstall.cmd"
"!PY!" -c "import pathlib, sys; ls=[l[6:] for l in pathlib.Path(sys.argv[1]).read_text(encoding='utf-8').splitlines() if l.startswith('::UN::')]; assert ls, 'no uninstaller template'; pathlib.Path(sys.argv[2]).write_bytes(('\r\n'.join(ls)+'\r\n').encode('utf-8'))" "!SELF!" "!INSTALL_DIR!\uninstall.cmd"
if errorlevel 1 (echo ERROR: could not write uninstall.cmd.& exit /b 1)
if not exist "!INSTALL_DIR!\uninstall.cmd" (echo ERROR: uninstall.cmd missing.& exit /b 1)
echo   wrote !INSTALL_DIR!\uninstall.cmd
echo.
echo Done. Run: "!INSTALL_DIR!\bin\labenv.cmd" --version
exit /b 0

:ask
set "%~3=%~2"
if "%ASSUME_YES%"=="1" exit /b 0
set "_A="
set /p "_A=%~1 [%~2]: "
if defined _A set "%~3=!_A!"
exit /b 0


::UN::@echo off
::UN::chcp 65001 >nul
::UN::setlocal EnableExtensions
::UN::set "ROOT=%~dp0"
::UN::if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
::UN::set "LE_DIR=%ROOT%"
::UN::set "PURGE=0"
::UN::if /i "%~1"=="/purge" set "PURGE=1"
::UN::powershell -NoProfile -ExecutionPolicy Bypass -Command "$r=@(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and ($_.ExecutablePath.StartsWith($env:LE_DIR+'\slots\', [StringComparison]::OrdinalIgnoreCase) -or $_.ExecutablePath.StartsWith($env:LE_DIR+'\python\', [StringComparison]::OrdinalIgnoreCase)) }); if($r.Count -gt 0){ exit 9 }"
::UN::if errorlevel 9 (
::UN::  echo LabEnv is still running. Close it and run this uninstaller again.
::UN::  exit /b 1
::UN::)
::UN::powershell -NoProfile -ExecutionPolicy Bypass -Command "$mf=$env:LE_DIR+'\install_manifest.txt'; if(Test-Path $mf){ Get-Content $mf | Where-Object { $_ } | ForEach-Object { if(Test-Path $_){ Remove-Item -Recurse -Force $_ -ErrorAction SilentlyContinue } } }; $b=$env:LE_DIR+'\bin'; $p=[Environment]::GetEnvironmentVariable('Path','User'); if($p -and ($p.Split(';') -contains $b)){ $parts=@($p.Split(';') | Where-Object { $_ -and $_ -ne $b }); [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'User') }"
::UN::echo Shortcuts and the user PATH entry were removed.
::UN::set "KEEP=y"
::UN::if "%PURGE%"=="1" set "KEEP=n"
::UN::if not "%PURGE%"=="1" set /p "KEEP=Keep user data (registry.db, managed environments, settings)? [y]: "
::UN::if /i "%KEEP%"=="n" goto :do_purge
::UN::for %%D in (slots tools launcher python bin downloads) do if exist "%ROOT%\%%D" rmdir /s /q "%ROOT%\%%D"
::UN::del /q "%ROOT%\manager_active_slot.json" "%ROOT%\install_manifest.txt" 2>nul
::UN::echo LabEnv was removed. User data is kept in "%ROOT%".
::UN::cd /d "%TEMP%"
::UN::(goto) 2>nul & del /q "%ROOT%\uninstall.cmd"
::UN:::do_purge
::UN::cd /d "%TEMP%"
::UN::(goto) 2>nul & rmdir /s /q "%ROOT%"
::WIZ::param([string]$Installer = '')
::WIZ::try {
::WIZ::  Add-Type -AssemblyName System.Windows.Forms
::WIZ::  Add-Type -AssemblyName System.Drawing
::WIZ::} catch { exit 99 }
::WIZ::[System.Windows.Forms.Application]::EnableVisualStyles()
::WIZ::$langKey = if ([Globalization.CultureInfo]::CurrentUICulture.Name -like 'zh*') { 'zh-TW' } else { 'en' }
::WIZ::$b64 = 'eyJlbiI6IHsidGl0bGUiOiAiTGFiRW52IFNldHVwIiwgImhlYWRpbmciOiAiV2VsY29tZSB0byBMYWJFbnYiLCAiaW50cm8iOiAiTGFiRW52IG1hbmFnZXMgaXNvbGF0ZWQgUHl0aG9uIGVudmlyb25tZW50cyBhbmQgbGFiIG1pY3JvLWFwcHMgd2l0aG91dCBjaGFuZ2luZyB5b3VyIHN5c3RlbSBQQVRIIG9yIHJlcXVpcmluZyBhZG1pbmlzdHJhdG9yIHJpZ2h0cy4iLCAic3RhdHVzX2NoZWNraW5nIjogIkNoZWNraW5nIHN5c3RlbSBlbnZpcm9ubWVudC4uLiIsICJzdGF0dXNfcmVhZHkiOiAiUmVhZHkgdG8gaW5zdGFsbC4gUmVxdWlyZWQgdG9vbHMgd2lsbCBiZSBkb3dubG9hZGVkIGF1dG9tYXRpY2FsbHkgaWYgbWlzc2luZy4iLCAic3RhdHVzX3V2IjogInV2IGVuZ2luZSIsICJzdGF0dXNfcHkiOiAiUHl0aG9uIDMuMTIrIiwgInN0YXR1c19leGlzdGluZyI6ICJFeGlzdGluZyBMYWJFbnYiLCAic3RhdHVzX2ZvdW5kIjogIkZvdW5kIiwgInN0YXR1c19hdXRvIjogIldpbGwgZmV0Y2ggYXV0b21hdGljYWxseSIsICJzdGF0dXNfbm9uZSI6ICJOb3QgaW5zdGFsbGVkIiwgInN0YXR1c191cGdyYWRlIjogIkluc3RhbGxlZCAoZGF0YSBrZXB0KSIsICJidG5faW5zdGFsbCI6ICJPbmUtQ2xpY2sgSW5zdGFsbCAoUmVjb21tZW5kZWQpIiwgImJ0bl9hZHZfc2hvdyI6ICJBZHZhbmNlZCBTZXR0aW5ncyAoUHJvKSAgKyIsICJidG5fYWR2X2hpZGUiOiAiQWR2YW5jZWQgU2V0dGluZ3MgKFBybykgIC0iLCAiYnRuX2xvZ19zaG93IjogIlNob3cgbGl2ZSBsb2cgICsiLCAiYnRuX2xvZ19oaWRlIjogIkhpZGUgbGl2ZSBsb2cgIC0iLCAibGJsX2RpciI6ICJJbnN0YWxsIGZvbGRlcjoiLCAiYnRuX2Jyb3dzZSI6ICJCcm93c2UuLi4iLCAiY2hrX2NsaSI6ICJDTEkgb25seSAobm8gZGVza3RvcCBHVUkpIiwgImNoa19zaG9ydGN1dCI6ICJDcmVhdGUgRGVza3RvcCBhbmQgU3RhcnQtbWVudSBzaG9ydGN1dHMgKG5vIGNvbnNvbGUgd2luZG93KSIsICJjaGtfcGF0aCI6ICJBZGQgbGFiZW52IGNvbW1hbmQgdG8gbXkgdXNlciBQQVRIIiwgImxibF92ZXIiOiAiUGluIHZlcnNpb24gKG9wdGlvbmFsKToiLCAibGJsX3doZWVsIjogIkxvY2FsIHdoZWVsIChvcHRpb25hbCk6IiwgImJ0bl93aGVlbCI6ICJDaG9vc2UuLi4iLCAiaW5zdGFsbGluZyI6ICJJbnN0YWxsaW5nIExhYkVudiwgcGxlYXNlIHdhaXQuLi4iLCAiZG9uZV9vayI6ICJJbnN0YWxsYXRpb24gY29tcGxldGUhIExhYkVudiBpcyByZWFkeSB0byB1c2UuIiwgImRvbmVfZmFpbCI6ICJJbnN0YWxsYXRpb24gZmFpbGVkLiBFeHBhbmQgdGhlIGxpdmUgbG9nIGZvciBkZXRhaWxzLiIsICJjaGtfbGF1bmNoIjogIkxhdW5jaCBMYWJFbnYgbm93IiwgImJ0bl9maW5pc2giOiAiRmluaXNoIiwgImJ0bl9jbG9zZSI6ICJDbG9zZSIsICJwaWNrX2RpciI6ICJTZWxlY3QgdGhlIHBhcmVudCBmb2xkZXIgZm9yIExhYkVudiIsICJwaWNrX3doZWVsIjogIlNlbGVjdCBMYWJFbnYgd2hlZWwgZmlsZSJ9LCAiemgtVFciOiB7InRpdGxlIjogIkxhYkVudiDlronoo53nsr7pnYgiLCAiaGVhZGluZyI6ICLmraHov47kvb/nlKggTGFiRW52IiwgImludHJvIjogIkxhYkVudiDngrrlr6bpqZflrqTlvq7nqIvlvI/mj5DkvpvpmpTpm6LnmoQgUHl0aG9uIOeSsOWig+euoeeQhu+8jOWFjeezu+e1seeuoeeQhuWToeasiumZkOOAgeS4jeaxoeafk+ezu+e1seWFqOWfnyBQQVRI44CCIiwgInN0YXR1c19jaGVja2luZyI6ICLmraPlnKjmqqLmn6Xns7vntbHnkrDlooMuLi4iLCAic3RhdHVzX3JlYWR5IjogIuW3sua6luWCmeWwsee3ku+8jOe8uuWwkeeahOWFg+S7tuWwh+WcqOWuieijneaZguiHquWLleS4i+i8ieOAgiIsICJzdGF0dXNfdXYiOiAidXYg5byV5pOOIiwgInN0YXR1c19weSI6ICJQeXRob24gMy4xMisiLCAic3RhdHVzX2V4aXN0aW5nIjogIuaXouaciSBMYWJFbnYiLCAic3RhdHVzX2ZvdW5kIjogIuW3suWFt+WCmSIsICJzdGF0dXNfYXV0byI6ICLlsIfoh6rli5XkuIvovIkiLCAic3RhdHVzX25vbmUiOiAi5bCa5pyq5a6J6KOdIiwgInN0YXR1c191cGdyYWRlIjogIuW3suWuieijne+8iOS/neeVmeizh+aWme+8iSIsICJidG5faW5zdGFsbCI6ICLkuIDpjbXlronoo53vvIjmjqjolqbvvIkiLCAiYnRuX2Fkdl9zaG93IjogIumAsumajuioreWumu+8iOWwiOalre+8iSAgKyIsICJidG5fYWR2X2hpZGUiOiAi6YCy6ZqO6Kit5a6a77yI5bCI5qWt77yJICAtIiwgImJ0bl9sb2dfc2hvdyI6ICLpoa/npLrljbPmmYLml6XoqowgICsiLCAiYnRuX2xvZ19oaWRlIjogIumaseiXj+WNs+aZguaXpeiqjCAgLSIsICJsYmxfZGlyIjogIuWuieijneizh+aWmeWkvu+8miIsICJidG5fYnJvd3NlIjogIueAj+imvS4uLiIsICJjaGtfY2xpIjogIuWDheWuieijneWRveS7pOWIl+aooeW8j++8iENMSe+8jOS4jeWQq+ahjOmdouS7i+mdou+8iSIsICJjaGtfc2hvcnRjdXQiOiAi5bu656uL5qGM6Z2i6IiH6ZaL5aeL5Yqf6IO96KGo5o235b6R77yI54Sh6buR56qX77yJIiwgImNoa19wYXRoIjogIuWwhyBsYWJlbnYg5oyH5Luk5Yqg5YWl5L2/55So6ICFIFBBVEgiLCAibGJsX3ZlciI6ICLmjIflrprniYjmnKzvvIjpgbjloavvvInvvJoiLCAibGJsX3doZWVsIjogIuacrOWcsCB3aGVlbCDmqpTvvIjpgbjloavvvInvvJoiLCAiYnRuX3doZWVsIjogIumBuOaTh+aqlOahiC4uLiIsICJpbnN0YWxsaW5nIjogIuato+WcqOWuieijnSBMYWJFbnbvvIzoq4vnqI3lgJkuLi4iLCAiZG9uZV9vayI6ICLlronoo53lrozmiJDvvIFMYWJFbnYg5bey5Y+v56uL5Y2z5L2/55So44CCIiwgImRvbmVfZmFpbCI6ICLlronoo53lpLHmlZfvvIzoq4vlsZXplovljbPmmYLml6Xoqozmn6XnnIvljp/lm6DjgIIiLCAiY2hrX2xhdW5jaCI6ICLnq4vljbPllZ/li5UgTGFiRW52IiwgImJ0bl9maW5pc2giOiAi5a6M5oiQIiwgImJ0bl9jbG9zZSI6ICLpl5zplokiLCAicGlja19kaXIiOiAi6KuL6YG45pOH6KaB5a6J6KOdIExhYkVudiDnmoTkuIrlsaTos4fmlpnlpL4iLCAicGlja193aGVlbCI6ICLoq4vpgbjmk4cgTGFiRW52IHdoZWVsIOaqlOahiCJ9fQ=='
::WIZ::$all = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64)) | ConvertFrom-Json
::WIZ::$T = $all.$langKey
::WIZ::$defaultDir = Join-Path $env:LOCALAPPDATA 'LabEnv'
::WIZ::$script:proc = $null
::WIZ::$script:logFile = $null
::WIZ::$script:logPos = [long]0
::WIZ::$script:advOpen = $false
::WIZ::$script:logOpen = $false
::WIZ::$script:finished = $false
::WIZ::$script:succeeded = $false
::WIZ::$form = New-Object System.Windows.Forms.Form
::WIZ::$form.Text = $T.title
::WIZ::$form.StartPosition = 'CenterScreen'
::WIZ::$form.FormBorderStyle = 'FixedDialog'
::WIZ::$form.MaximizeBox = $false
::WIZ::$form.TopMost = $true
::WIZ::$form.AutoScaleMode = 'Font'
::WIZ::$form.ClientSize = New-Object System.Drawing.Size(560, 320)
::WIZ::$titleFont = New-Object System.Drawing.Font('Segoe UI', 14, [System.Drawing.FontStyle]::Bold)
::WIZ::$lblTitle = New-Object System.Windows.Forms.Label
::WIZ::$lblTitle.Text = $T.heading; $lblTitle.Font = $titleFont
::WIZ::$lblTitle.SetBounds(22, 18, 516, 30)
::WIZ::$lblIntro = New-Object System.Windows.Forms.Label
::WIZ::$lblIntro.Text = $T.intro; $lblIntro.SetBounds(22, 52, 516, 40)
::WIZ::$haveUv = $null -ne (Get-Command uv -ErrorAction SilentlyContinue)
::WIZ::$havePy = $null -ne (Get-Command py -ErrorAction SilentlyContinue)
::WIZ::$haveLe = Test-Path (Join-Path $defaultDir 'manager_active_slot.json')
::WIZ::$uvText = if ($haveUv) { $T.status_found } else { $T.status_auto }
::WIZ::$pyText = if ($havePy) { $T.status_found } else { $T.status_auto }
::WIZ::$leText = if ($haveLe) { $T.status_upgrade } else { $T.status_none }
::WIZ::$lblInv = New-Object System.Windows.Forms.Label
::WIZ::$lblInv.Text = ($T.status_uv + ': ' + $uvText + '   |   ' + $T.status_py + ': ' + $pyText + '   |   ' + $T.status_existing + ': ' + $leText)
::WIZ::$lblInv.SetBounds(22, 100, 516, 22)
::WIZ::$lblInv.ForeColor = [System.Drawing.Color]::DimGray
::WIZ::$lblStatus = New-Object System.Windows.Forms.Label
::WIZ::$lblStatus.Text = $T.status_ready; $lblStatus.SetBounds(22, 134, 516, 24)
::WIZ::$prog = New-Object System.Windows.Forms.ProgressBar
::WIZ::$prog.SetBounds(22, 162, 516, 18); $prog.Style = 'Blocks'; $prog.Value = 0
::WIZ::$btnInstall = New-Object System.Windows.Forms.Button
::WIZ::$btnInstall.Text = $T.btn_install; $btnInstall.SetBounds(22, 194, 516, 44)
::WIZ::$btnInstall.Font = New-Object System.Drawing.Font('Segoe UI', 10, [System.Drawing.FontStyle]::Bold)
::WIZ::$chkLaunch = New-Object System.Windows.Forms.CheckBox
::WIZ::$chkLaunch.Text = $T.chk_launch; $chkLaunch.Checked = $true; $chkLaunch.Visible = $false
::WIZ::$chkLaunch.SetBounds(22, 246, 320, 24)
::WIZ::$btnAdv = New-Object System.Windows.Forms.Button
::WIZ::$btnAdv.Text = $T.btn_adv_show; $btnAdv.SetBounds(22, 276, 210, 28)
::WIZ::$btnLog = New-Object System.Windows.Forms.Button
::WIZ::$btnLog.Text = $T.btn_log_show; $btnLog.SetBounds(242, 276, 160, 28)
::WIZ::$btnFinish = New-Object System.Windows.Forms.Button
::WIZ::$btnFinish.Text = $T.btn_close; $btnFinish.SetBounds(428, 276, 110, 28)
::WIZ::$pnlAdv = New-Object System.Windows.Forms.Panel
::WIZ::$pnlAdv.SetBounds(22, 316, 516, 166); $pnlAdv.Visible = $false; $pnlAdv.BorderStyle = 'FixedSingle'
::WIZ::$lblDir = New-Object System.Windows.Forms.Label; $lblDir.Text = $T.lbl_dir; $lblDir.SetBounds(10, 12, 130, 22)
::WIZ::$txtDir = New-Object System.Windows.Forms.TextBox; $txtDir.Text = $defaultDir; $txtDir.SetBounds(142, 10, 276, 24)
::WIZ::$btnDir = New-Object System.Windows.Forms.Button; $btnDir.Text = $T.btn_browse; $btnDir.SetBounds(424, 9, 80, 25)
::WIZ::$chkCli = New-Object System.Windows.Forms.CheckBox; $chkCli.Text = $T.chk_cli; $chkCli.SetBounds(12, 42, 480, 22)
::WIZ::$chkShortcut = New-Object System.Windows.Forms.CheckBox; $chkShortcut.Text = $T.chk_shortcut; $chkShortcut.Checked = $true; $chkShortcut.SetBounds(12, 66, 480, 22)
::WIZ::$chkPath = New-Object System.Windows.Forms.CheckBox; $chkPath.Text = $T.chk_path; $chkPath.Checked = $true; $chkPath.SetBounds(12, 90, 480, 22)
::WIZ::$lblVer = New-Object System.Windows.Forms.Label; $lblVer.Text = $T.lbl_ver; $lblVer.SetBounds(10, 118, 130, 22)
::WIZ::$txtVer = New-Object System.Windows.Forms.TextBox; $txtVer.SetBounds(142, 115, 110, 24)
::WIZ::$lblWhl = New-Object System.Windows.Forms.Label; $lblWhl.Text = $T.lbl_wheel; $lblWhl.SetBounds(10, 142, 130, 20)
::WIZ::$txtWhl = New-Object System.Windows.Forms.TextBox; $txtWhl.SetBounds(142, 139, 276, 22)
::WIZ::$btnWhl = New-Object System.Windows.Forms.Button; $btnWhl.Text = $T.btn_wheel; $btnWhl.SetBounds(424, 138, 80, 24)
::WIZ::$pnlAdv.Controls.AddRange(@($lblDir,$txtDir,$btnDir,$chkCli,$chkShortcut,$chkPath,$lblVer,$txtVer,$lblWhl,$txtWhl,$btnWhl))
::WIZ::$txtLog = New-Object System.Windows.Forms.TextBox
::WIZ::$txtLog.Multiline = $true; $txtLog.ReadOnly = $true; $txtLog.ScrollBars = 'Vertical'
::WIZ::$txtLog.Font = New-Object System.Drawing.Font('Consolas', 8.5)
::WIZ::$txtLog.Visible = $false
::WIZ::$form.Controls.AddRange(@($lblTitle,$lblIntro,$lblInv,$lblStatus,$prog,$btnInstall,$chkLaunch,$btnAdv,$btnLog,$btnFinish,$pnlAdv,$txtLog))
::WIZ::function Update-Layout {
::WIZ::  $y = 316
::WIZ::  if ($script:advOpen) { $pnlAdv.Top = $y; $pnlAdv.Visible = $true; $y += 176 } else { $pnlAdv.Visible = $false }
::WIZ::  if ($script:logOpen) { $txtLog.SetBounds(22, $y, 516, 170); $txtLog.Visible = $true; $y += 180 } else { $txtLog.Visible = $false }
::WIZ::  $form.ClientSize = New-Object System.Drawing.Size(560, $y)
::WIZ::}
::WIZ::$btnAdv.Add_Click({ $script:advOpen = -not $script:advOpen; $btnAdv.Text = if ($script:advOpen) { $T.btn_adv_hide } else { $T.btn_adv_show }; Update-Layout })
::WIZ::$btnLog.Add_Click({ $script:logOpen = -not $script:logOpen; $btnLog.Text = if ($script:logOpen) { $T.btn_log_hide } else { $T.btn_log_show }; Update-Layout })
::WIZ::$btnDir.Add_Click({ $d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description = $T.pick_dir; if ($d.ShowDialog($form) -eq 'OK') { $txtDir.Text = Join-Path $d.SelectedPath 'LabEnv' } })
::WIZ::$btnWhl.Add_Click({ $d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = $T.pick_wheel; $d.Filter = 'Python wheel (*.whl)|*.whl|All files (*.*)|*.*'; if ($d.ShowDialog($form) -eq 'OK') { $txtWhl.Text = $d.FileName } })
::WIZ::$timer = New-Object System.Windows.Forms.Timer; $timer.Interval = 80
::WIZ::$timer.Add_Tick({
::WIZ::  if ($script:logFile -and (Test-Path $script:logFile)) {
::WIZ::    try {
::WIZ::      $fs = New-Object IO.FileStream($script:logFile, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
::WIZ::      if ($fs.Length -gt $script:logPos) {
::WIZ::        [void]$fs.Seek($script:logPos, [IO.SeekOrigin]::Begin)
::WIZ::        $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8, $false)
::WIZ::        $chunk = $sr.ReadToEnd()
::WIZ::        $script:logPos = $fs.Position
::WIZ::        $sr.Dispose()
::WIZ::        if ($chunk) { $txtLog.AppendText($chunk) }
::WIZ::      } else { $fs.Dispose() }
::WIZ::    } catch {}
::WIZ::  }
::WIZ::  if ($script:proc -ne $null -and $script:proc.HasExited) {
::WIZ::    $timer.Stop()
::WIZ::    if ($script:logFile -and (Test-Path $script:logFile)) {
::WIZ::      try {
::WIZ::        $fs = New-Object IO.FileStream($script:logFile, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
::WIZ::        if ($fs.Length -gt $script:logPos) {
::WIZ::          [void]$fs.Seek($script:logPos, [IO.SeekOrigin]::Begin)
::WIZ::          $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8, $false)
::WIZ::          $chunk = $sr.ReadToEnd()
::WIZ::          $sr.Dispose()
::WIZ::          if ($chunk) { $txtLog.AppendText($chunk) }
::WIZ::        } else { $fs.Dispose() }
::WIZ::      } catch {}
::WIZ::      Remove-Item -LiteralPath $script:logFile -Force -ErrorAction SilentlyContinue
::WIZ::    }
::WIZ::    $rc = $script:proc.ExitCode
::WIZ::    $prog.Style = 'Blocks'; $prog.Value = if ($rc -eq 0) { 100 } else { 0 }
::WIZ::    $script:finished = $true; $script:succeeded = ($rc -eq 0)
::WIZ::    if ($rc -eq 0) {
::WIZ::      $lblStatus.Text = $T.done_ok
::WIZ::      $chkLaunch.Visible = (-not $chkCli.Checked)
::WIZ::      $btnFinish.Text = $T.btn_finish
::WIZ::    } else {
::WIZ::      $lblStatus.Text = $T.done_fail
::WIZ::      $script:logOpen = $true; $btnLog.Text = $T.btn_log_hide; Update-Layout
::WIZ::      $btnInstall.Enabled = $true
::WIZ::    }
::WIZ::    $btnFinish.Enabled = $true
::WIZ::    $script:proc = $null
::WIZ::  }
::WIZ::})
::WIZ::$btnInstall.Add_Click({
::WIZ::  $btnInstall.Enabled = $false; $btnFinish.Enabled = $false
::WIZ::  $lblStatus.Text = $T.installing; $prog.Style = 'Marquee'; $prog.MarqueeAnimationSpeed = 25
::WIZ::  $argsList = @(('"' + $Installer + '"'), '/Y', '/DIR', ('"' + $txtDir.Text.Trim() + '"'))
::WIZ::  if ($chkCli.Checked) { $argsList += '/CLI' } else { $argsList += '/GUI' }
::WIZ::  if (-not $chkShortcut.Checked) { $argsList += '/NOSHORTCUT' }
::WIZ::  if (-not $chkPath.Checked) { $argsList += '/NOPATH' }
::WIZ::  if ($txtVer.Text.Trim()) { $argsList += @('/VERSION', ('"' + $txtVer.Text.Trim() + '"')) }
::WIZ::  if ($txtWhl.Text.Trim()) { $argsList += @('/WHEEL', ('"' + $txtWhl.Text.Trim() + '"')) }
::WIZ::  $txtLog.Clear(); $script:logPos = [long]0
::WIZ::  $script:logFile = Join-Path $env:TEMP ('labenv-install-' + [guid]::NewGuid().ToString('N') + '.log')
::WIZ::  $inner = ($argsList -join ' ') + ' > "' + $script:logFile + '" 2>&1'
::WIZ::  $psi = New-Object System.Diagnostics.ProcessStartInfo
::WIZ::  $psi.FileName = 'cmd.exe'
::WIZ::  $psi.Arguments = '/s /c "' + $inner + '"'
::WIZ::  $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
::WIZ::  $p = New-Object System.Diagnostics.Process; $p.StartInfo = $psi
::WIZ::  [void]$p.Start()
::WIZ::  $script:proc = $p; $timer.Start()
::WIZ::})
::WIZ::$btnFinish.Add_Click({
::WIZ::  if ($script:succeeded -and $chkLaunch.Visible -and $chkLaunch.Checked) {
::WIZ::    $guiCmd = Join-Path $txtDir.Text.Trim() 'bin\labenv-gui.cmd'
::WIZ::    if (Test-Path $guiCmd) { Start-Process -FilePath $guiCmd -WindowStyle Hidden }
::WIZ::  }
::WIZ::  $form.Close()
::WIZ::})
::WIZ::[void]$form.ShowDialog()
::WIZ::exit 0
