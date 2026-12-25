@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "SELF=%~f0"
rem LabEnv bootstrap installer for Windows. No MSI, no preinstalled Python, no admin rights.
rem Options: /Y  /CLI  /GUI  /DIR path  /WHEEL file  /VERSION x.y.z  /OFFLINE  /NOSHORTCUT  /NOPATH
rem Env:     LABENV_INSTALL_VERSION  LABENV_INSTALL_WHEEL  LABENV_INSTALL_REPO  LABENV_GITHUB_TOKEN
rem Note:    install paths containing an exclamation mark are not supported.

set "ASSUME_YES=0"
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
