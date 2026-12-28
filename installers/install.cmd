@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONUTF8=1"
set "SELF=%~f0"
rem LabEnv bootstrap installer for Windows. No MSI, no preinstalled Python, no admin rights.
rem Options: /Y  /CLI  /GUI  /DIR path  /WHEEL file  /VERSION x.y.z  /LANG code  /OFFLINE  /NOSHORTCUT  /NOPATH
rem Env:     LABENV_INSTALL_VERSION  LABENV_INSTALL_WHEEL  LABENV_INSTALL_REPO  LABENV_INSTALL_LANG  LABENV_GITHUB_TOKEN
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
set "LE_LANG="
if defined LABENV_INSTALL_LANG set "LE_LANG=%LABENV_INSTALL_LANG%"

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
if /i "%~1"=="/LANG" (set "LE_LANG=%~2" & shift /1 & shift /1 & goto :parse)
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
    powershell -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "!WIZ_PS1!" -Installer "!SELF!" -Lang "!LE_LANG!"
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

set "UV_SEED="
if not defined UV_BIN if exist "!INSTALL_DIR!\tools\uv\uv.exe" set "UV_BIN=!INSTALL_DIR!\tools\uv\uv.exe"
if not defined UV_BIN (
  if "%OFFLINE%"=="1" (echo ERROR: uv is missing and /OFFLINE was requested.& exit /b 1)
  echo   downloading standalone uv
  set "LE_UVDIR=!INSTALL_DIR!\tools\uv"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $a='x86_64'; if($env:PROCESSOR_ARCHITECTURE -eq 'ARM64'){$a='aarch64'}; $n='uv-'+$a+'-pc-windows-msvc.zip'; $u='https://github.com/astral-sh/uv/releases/latest/download/'+$n; $t=Join-Path $env:TEMP ('labenv-uv-'+[guid]::NewGuid().ToString('N')); New-Item -ItemType Directory -Path $t | Out-Null; Invoke-WebRequest -Uri $u -OutFile ($t+'\'+$n) -UseBasicParsing; try{ $s=(Invoke-WebRequest -Uri ($u+'.sha256') -UseBasicParsing).Content; if($s -is [byte[]]){$s=[Text.Encoding]::ASCII.GetString($s)}; $want=($s.ToString().Trim().Split(' ')[0]).ToLower(); $got=(Get-FileHash ($t+'\'+$n) -Algorithm SHA256).Hash.ToLower(); if($want -ne $got){ throw 'uv checksum mismatch' } }catch{ if($_.Exception.Message -match 'mismatch'){ exit 3 } }; Expand-Archive -LiteralPath ($t+'\'+$n) -DestinationPath $env:LE_UVDIR -Force; $uvExe=Join-Path $env:LE_UVDIR 'uv.exe'; if(-not (Test-Path -LiteralPath $uvExe)){ $found=Get-ChildItem -LiteralPath $env:LE_UVDIR -Filter 'uv.exe' -Recurse | Select-Object -First 1; if($found){ Move-Item -LiteralPath $found.FullName -Destination $uvExe -Force } }; if(-not (Test-Path -LiteralPath $uvExe)){ throw 'uv.exe missing after extraction' }; Remove-Item -LiteralPath $t -Recurse -Force"
  if errorlevel 1 (echo ERROR: could not obtain uv.& exit /b 1)
  set "UV_BIN=!INSTALL_DIR!\tools\uv\uv.exe"
  "!UV_BIN!" --version >nul 2>&1
  if errorlevel 1 (echo ERROR: downloaded uv is not executable.& exit /b 1)
)
if /i "!UV_BIN!"=="!INSTALL_DIR!\tools\uv\uv.exe" set "UV_SEED=!INSTALL_DIR!\tools\uv\uv.exe"

set "UV_OFF="
set "UV_PY_PREF="
if "%OFFLINE%"=="1" (
  set "UV_OFF=--offline"
) else (
  set "UV_PY_PREF=--python-preference only-managed"
)
set "SLOT=!INSTALL_DIR!\slots\slot_a"
if exist "!SLOT!" (
  echo   replacing existing slot_a
  rmdir /s /q "!SLOT!"
)
"!UV_BIN!" !UV_OFF! venv !UV_PY_PREF! --python 3.12 "!SLOT!" >nul
if errorlevel 1 (echo ERROR: could not create slot_a.& exit /b 1)
echo   slot_a created with managed Python 3.12

if not defined WHEEL (
  if "%OFFLINE%"=="1" (echo ERROR: no /WHEEL given and /OFFLINE was requested.& exit /b 1)
  set "LE_VERSION=!LE_VERSION!"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $h=@{}; if($env:LABENV_GITHUB_TOKEN){$h['Authorization']='Bearer '+$env:LABENV_GITHUB_TOKEN}; $api='https://api.github.com/repos/'+$env:LE_REPO+'/releases/'; if($env:LE_VERSION){$u=$api+'tags/v'+$env:LE_VERSION.TrimStart('v')}else{$u=$api+'latest'}; $r=Invoke-RestMethod -Uri $u -Headers $h; $tag=$r.tag_name; $ver=$tag.TrimStart('v'); $dl='https://github.com/'+$env:LE_REPO+'/releases/download/'+$tag; $w='labenv-'+$ver+'-py3-none-any.whl'; $d=$env:LE_DIR+'\downloads'; Invoke-WebRequest -Uri ($dl+'/'+$w) -Headers $h -OutFile ($d+'\'+$w) -UseBasicParsing; Invoke-WebRequest -Uri ($dl+'/checksums.txt') -Headers $h -OutFile ($d+'\checksums.txt') -UseBasicParsing; $line=Get-Content ($d+'\checksums.txt') | Where-Object { $_ -match ('[ *]'+[regex]::Escape($w)+'$') } | Select-Object -First 1; if(-not $line){ Write-Host 'checksums.txt has no entry for the wheel'; exit 4 }; $want=$line.Split(' ')[0].ToLower(); $got=(Get-FileHash ($d+'\'+$w) -Algorithm SHA256).Hash.ToLower(); if($want -ne $got){ Write-Host 'SHA-256 mismatch'; exit 3 }; Write-Host ('verified SHA-256 of '+$w); [IO.File]::WriteAllText((Join-Path $d 'wheel_name.txt'), $w, (New-Object Text.UTF8Encoding $false))"
  if errorlevel 1 (echo ERROR: release download or verification failed.& exit /b 1)
  set "WHEEL_NAME="
  set /p WHEEL_NAME=<"!INSTALL_DIR!\downloads\wheel_name.txt"
  del /q "!INSTALL_DIR!\downloads\wheel_name.txt" >nul 2>&1
  set "WHEEL=!INSTALL_DIR!\downloads\!WHEEL_NAME!"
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

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')"`) do set "NOW=%%D"
"!PY!" -c "import json, pathlib, sys; p=pathlib.Path(sys.argv[1]); tmp=p.with_suffix(p.suffix+'.tmp'); tmp.write_text(json.dumps({'schema_version':1,'active_slot':'slot_a','active_version':sys.argv[2],'previous_slot':None,'previous_version':None,'updated_at':sys.argv[3]}, indent=2)+'\n', encoding='utf-8'); tmp.replace(p)" "!INSTALL_DIR!\manager_active_slot.json" "!INST_VER!" "!NOW!"
if errorlevel 1 (echo ERROR: could not write manager_active_slot.json.& exit /b 1)

if defined LE_LANG goto :do_seed_settings
if defined UV_SEED goto :do_seed_settings
if defined LABENV_INSTALL_REPO goto :do_seed_settings
goto :skip_seed_settings
:do_seed_settings
set "LE_SEED_LANG=!LE_LANG!"
set "LE_SEED_UV=!UV_SEED!"
set "LE_SEED_REPO=!LABENV_INSTALL_REPO!"
set "LE_SEED_PATH=!INSTALL_DIR!\settings.json"
"!PY!" -c "import json, os, pathlib; from labenv.core.config import Settings; from labenv.core.i18n import SUPPORTED_LOCALES; lang = os.environ.get('LE_SEED_LANG', '').strip(); uv_p = os.environ.get('LE_SEED_UV', '').strip(); repo = os.environ.get('LE_SEED_REPO', '').strip(); p = pathlib.Path(os.environ['LE_SEED_PATH']); raw = json.loads(p.read_text(encoding='utf-8')) if p.is_file() else {}; raw = raw if isinstance(raw, dict) else {}; s = Settings.load(p); ok_lang = bool(lang not in ('', 'system') and lang in SUPPORTED_LOCALES and (not raw.get('language') or raw.get('language') == 'system')); ok_uv = bool(uv_p and pathlib.Path(uv_p).is_file() and not raw.get('uv_binary_path')); ok_repo = bool(repo and raw.get('manager_github_repo') not in (repo,)); ok_lang and setattr(s, 'language', lang); ok_uv and setattr(s, 'uv_binary_path', str(pathlib.Path(uv_p).resolve())); ok_repo and setattr(s, 'manager_github_repo', repo); (ok_lang or ok_uv or ok_repo) and s.save(p)"
if errorlevel 1 (echo ERROR: could not seed settings.json.& exit /b 1)
:skip_seed_settings

"!PY!" -c "import pathlib, sys; q, pc = chr(34), chr(37); root, slot, mode = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2]).resolve(), sys.argv[3]; cfg = slot / 'pyvenv.cfg'; txt = cfg.read_text(encoding='utf-8', errors='replace') if cfg.is_file() else ''; home = ''; [home := l.split('=',1)[1].strip() for l in txt.splitlines() if l.strip().lower().startswith('home') and '=' in l]; bh = pathlib.Path(home).resolve() if home else (slot / 'Scripts'); bh = bh if (bh / 'python.exe').is_file() else (slot / 'Scripts'); rel = lambda exe: (pc + 'LE_ROOT' + pc + '\\' + str(exe.relative_to(root)).replace('/', '\\')) if exe.is_relative_to(root) else str(exe); hdr = ['@echo off', 'chcp 65001 >nul', 'setlocal', f'set {q}PYTHONUTF8=1{q}', f'for {pc}{pc}I in ({q}{pc}~dp0..{q}) do set {q}LE_ROOT={pc}{pc}~fI{q}']; lr = q + pc + 'LE_ROOT' + pc + '\\launcher\\launcher.py' + q; py_ref = q + rel(bh / 'python.exe') + q; pyw_ref = q + rel(bh / 'pythonw.exe') + q; (root / 'bin' / 'labenv.cmd').write_bytes(('\r\n'.join(hdr + [f'{py_ref} {lr} cli {pc}*']) + '\r\n').encode('utf-8')); mode == 'gui' and (root / 'bin' / 'labenv-gui.cmd').write_bytes(('\r\n'.join(hdr + [f'start {q}{q} {pyw_ref} {lr} gui {pc}*']) + '\r\n').encode('utf-8'))" "!INSTALL_DIR!" "!SLOT!" "!MODE!"
if errorlevel 1 (echo ERROR: could not write launcher wrappers.& exit /b 1)

type nul > "!INSTALL_DIR!\install_manifest.txt"
if /i "!DO_SHORTCUT!"=="y" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$cfg=Join-Path $env:LE_DIR 'slots\slot_a\pyvenv.cfg'; $bh=Join-Path $env:LE_DIR 'slots\slot_a\Scripts'; if(Test-Path -LiteralPath $cfg){ $hl=Get-Content -LiteralPath $cfg -Encoding UTF8 | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -Last 1; if($hl){ $cand=($hl -split '=',2)[1].Trim(); if(Test-Path -LiteralPath (Join-Path $cand 'pythonw.exe')){ $bh=$cand } } }; $w=New-Object -ComObject WScript.Shell; $q=[char]34; $sm=Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\LabEnv'; New-Item -ItemType Directory -Force -Path $sm | Out-Null; $mf=Join-Path $env:LE_DIR 'install_manifest.txt'; $targets=@((Join-Path ([Environment]::GetFolderPath('Desktop')) 'LabEnv.lnk'), (Join-Path $sm 'LabEnv.lnk')); foreach($t in $targets){ $l=$w.CreateShortcut($t); $l.TargetPath=(Join-Path $bh 'pythonw.exe'); $l.Arguments=$q+(Join-Path $env:LE_DIR 'launcher\launcher.py')+$q+' gui'; $l.WorkingDirectory=$env:LE_DIR; $l.Description='LabEnv'; $l.Save(); Add-Content -LiteralPath $mf -Value $t -Encoding UTF8 }; Add-Content -LiteralPath $mf -Value $sm -Encoding UTF8"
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
::UN::powershell -NoProfile -ExecutionPolicy Bypass -Command "$mf=Join-Path $env:LE_DIR 'install_manifest.txt'; if(Test-Path -LiteralPath $mf){ Get-Content -LiteralPath $mf -Encoding UTF8 | Where-Object { $_ } | ForEach-Object { if(Test-Path -LiteralPath $_){ Remove-Item -LiteralPath $_ -Recurse -Force -ErrorAction SilentlyContinue } } }; $b=Join-Path $env:LE_DIR 'bin'; $p=[Environment]::GetEnvironmentVariable('Path','User'); if($p -and ($p.Split(';') -contains $b)){ $parts=@($p.Split(';') | Where-Object { $_ -and $_ -ne $b }); [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'User') }"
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
::WIZ::param([string]$Installer = '', [string]$Lang = '')
::WIZ::try {
::WIZ::  Add-Type -AssemblyName System.Windows.Forms
::WIZ::  Add-Type -AssemblyName System.Drawing
::WIZ::} catch { exit 99 }
::WIZ::[System.Windows.Forms.Application]::EnableVisualStyles()
::WIZ::$b64 = 'eyJlbiI6eyJsYW5nX25hbWUiOiJFbmdsaXNoIiwidGl0bGUiOiJMYWJFbnYgU2V0dXAiLCJoZWFkaW5nIjoiV2VsY29tZSB0byBMYWJFbnYiLCJpbnRybyI6IkxhYkVudiBtYW5hZ2VzIGlzb2xhdGVkIFB5dGhvbiBlbnZpcm9ubWVudHMgYW5kIGxhYiBtaWNyby1hcHBzIHdpdGhvdXQgY2hhbmdpbmcgeW91ciBzeXN0ZW0gUEFUSCBvciByZXF1aXJpbmcgYWRtaW5pc3RyYXRvciByaWdodHMuIiwic3RhdHVzX2NoZWNraW5nIjoiQ2hlY2tpbmcgc3lzdGVtIGVudmlyb25tZW50Li4uIiwic3RhdHVzX3JlYWR5IjoiUmVhZHkgdG8gaW5zdGFsbC4gUmVxdWlyZWQgdG9vbHMgd2lsbCBiZSBkb3dubG9hZGVkIGF1dG9tYXRpY2FsbHkgaWYgbWlzc2luZy4iLCJzdGF0dXNfdXYiOiJ1diBlbmdpbmUiLCJzdGF0dXNfcHkiOiJQeXRob24gMy4xMisiLCJzdGF0dXNfZXhpc3RpbmciOiJFeGlzdGluZyBMYWJFbnYiLCJzdGF0dXNfZm91bmQiOiJGb3VuZCIsInN0YXR1c19hdXRvIjoiV2lsbCBmZXRjaCBhdXRvbWF0aWNhbGx5Iiwic3RhdHVzX25vbmUiOiJOb3QgaW5zdGFsbGVkIiwic3RhdHVzX3VwZ3JhZGUiOiJJbnN0YWxsZWQgKGRhdGEga2VwdCkiLCJidG5faW5zdGFsbCI6Ik9uZS1DbGljayBJbnN0YWxsIChSZWNvbW1lbmRlZCkiLCJidG5fYWR2X3Nob3ciOiJBZHZhbmNlZCBTZXR0aW5ncyAoUHJvKSAgKyIsImJ0bl9hZHZfaGlkZSI6IkFkdmFuY2VkIFNldHRpbmdzIChQcm8pICAtIiwiYnRuX2xvZ19zaG93IjoiU2hvdyBsaXZlIGxvZyAgKyIsImJ0bl9sb2dfaGlkZSI6IkhpZGUgbGl2ZSBsb2cgIC0iLCJsYmxfZGlyIjoiSW5zdGFsbCBmb2xkZXI6IiwiYnRuX2Jyb3dzZSI6IkJyb3dzZS4uLiIsImNoa19jbGkiOiJDTEkgb25seSAobm8gZGVza3RvcCBHVUkpIiwiY2hrX3Nob3J0Y3V0IjoiQ3JlYXRlIERlc2t0b3AgYW5kIFN0YXJ0LW1lbnUgc2hvcnRjdXRzIChubyBjb25zb2xlIHdpbmRvdykiLCJjaGtfcGF0aCI6IkFkZCBsYWJlbnYgY29tbWFuZCB0byBteSB1c2VyIFBBVEgiLCJsYmxfdmVyIjoiUGluIHZlcnNpb24gKG9wdGlvbmFsKToiLCJsYmxfd2hlZWwiOiJMb2NhbCB3aGVlbCAob3B0aW9uYWwpOiIsImJ0bl93aGVlbCI6IkNob29zZS4uLiIsImluc3RhbGxpbmciOiJJbnN0YWxsaW5nIExhYkVudiwgcGxlYXNlIHdhaXQuLi4iLCJkb25lX29rIjoiSW5zdGFsbGF0aW9uIGNvbXBsZXRlISBMYWJFbnYgaXMgcmVhZHkgdG8gdXNlLiIsImRvbmVfZmFpbCI6Ikluc3RhbGxhdGlvbiBmYWlsZWQuIEV4cGFuZCB0aGUgbGl2ZSBsb2cgZm9yIGRldGFpbHMuIiwiY2hrX2xhdW5jaCI6IkxhdW5jaCBMYWJFbnYgbm93IiwiYnRuX2ZpbmlzaCI6IkZpbmlzaCIsImJ0bl9jbG9zZSI6IkNsb3NlIiwicGlja19kaXIiOiJTZWxlY3QgdGhlIHBhcmVudCBmb2xkZXIgZm9yIExhYkVudiIsInBpY2tfd2hlZWwiOiJTZWxlY3QgTGFiRW52IHdoZWVsIGZpbGUiLCJzb3VyY2VfZ2l0aHViIjoiU291cmNlOiBHaXRIdWIgbGF0ZXN0IHJlbGVhc2UgKHt2ZXJ9KSIsInNvdXJjZV93aGVlbCI6IlNvdXJjZTogTG9jYWwgd2hlZWwgKHtmaWxlfSkiLCJkb25lX29rX3ZlciI6Ikluc3RhbGxhdGlvbiBjb21wbGV0ZSEgSW5zdGFsbGVkIExhYkVudiB2e3Zlcn0uIn0sInpoLVRXIjp7ImxhbmdfbmFtZSI6Iue5gemrlOS4reaWhyIsInRpdGxlIjoiTGFiRW52IOWuieijneeyvumdiCIsImhlYWRpbmciOiLmraHov47kvb/nlKggTGFiRW52IiwiaW50cm8iOiJMYWJFbnYg5pyD5Zyo542o56uL6ZqU6Zui55qE6Jmb5pOs55Kw5aKD5Lit566h55CG5a+m6amX5a6kIFB5dGhvbiDlvq7nqIvlvI/vvIznhKHpoIjns7vntbHnrqHnkIblk6HmrIrpmZDvvIzkuZ/kuI3mnIPmm7Tli5Xns7vntbHlhajln58gUEFUSOOAgiIsInN0YXR1c19jaGVja2luZyI6Iuato+WcqOaqouafpeezu+e1seeSsOWigy4uLiIsInN0YXR1c19yZWFkeSI6IuW3sua6luWCmeWwsee3ku+8jOe8uuWwkeeahOW3peWFt+acg+WcqOWuieijneaZguiHquWLleS4i+i8ieOAgiIsInN0YXR1c191diI6InV2IOW8leaTjiIsInN0YXR1c19weSI6IlB5dGhvbiAzLjEyKyIsInN0YXR1c19leGlzdGluZyI6IuaXouaciSBMYWJFbnYiLCJzdGF0dXNfZm91bmQiOiLlt7Lmib7liLAiLCJzdGF0dXNfYXV0byI6IuWwh+iHquWLleS4i+i8iSIsInN0YXR1c19ub25lIjoi5bCa5pyq5a6J6KOdIiwic3RhdHVzX3VwZ3JhZGUiOiLlt7Llronoo53vvIjkv53nlZnos4fmlpnvvIkiLCJidG5faW5zdGFsbCI6IuS4gOmNteWuieijne+8iOaOqOiWpu+8iSIsImJ0bl9hZHZfc2hvdyI6IumAsumajuioreWumu+8iOWwiOalre+8iSAgKyIsImJ0bl9hZHZfaGlkZSI6IumAsumajuioreWumu+8iOWwiOalre+8iSAgLSIsImJ0bl9sb2dfc2hvdyI6Iumhr+ekuuWNs+aZguaXpeiqjCAgKyIsImJ0bl9sb2dfaGlkZSI6IumaseiXj+WNs+aZguaXpeiqjCAgLSIsImxibF9kaXIiOiLlronoo53os4fmlpnlpL7vvJoiLCJidG5fYnJvd3NlIjoi54CP6Ka9Li4uIiwiY2hrX2NsaSI6IuWDheWuieijneWRveS7pOWIl+W3peWFt++8iENMSe+8jOS4jeWQq+ahjOmdouS7i+mdou+8iSIsImNoa19zaG9ydGN1dCI6IuW7uueri+ahjOmdouiIh+mWi+Wni+WKn+iDveihqOaNt+W+ke+8iOeEoem7keeql++8iSIsImNoa19wYXRoIjoi5bCHIGxhYmVudiDmjIfku6TliqDlhaXkvb/nlKjogIUgUEFUSCIsImxibF92ZXIiOiLmjIflrprniYjmnKzvvIjpgbjloavvvInvvJoiLCJsYmxfd2hlZWwiOiLmnKzlnLAgd2hlZWwg5qqU77yI6YG45aGr77yJ77yaIiwiYnRuX3doZWVsIjoi6YG45pOH5qqU5qGILi4uIiwiaW5zdGFsbGluZyI6Iuato+WcqOWuieijnSBMYWJFbnbvvIzoq4vnqI3lgJkuLi4iLCJkb25lX29rIjoi5a6J6KOd5a6M5oiQ77yBTGFiRW52IOW3suWPr+eri+WNs+S9v+eUqOOAgiIsImRvbmVfZmFpbCI6IuWuieijneWkseaVl++8jOiri+WxlemWi+WNs+aZguaXpeiqjOaqouafpeWOn+WboOOAgiIsImNoa19sYXVuY2giOiLnq4vljbPllZ/li5UgTGFiRW52IiwiYnRuX2ZpbmlzaCI6IuWujOaIkCIsImJ0bl9jbG9zZSI6IumXnOmWiSIsInBpY2tfZGlyIjoi6KuL6YG45pOH6KaB5a6J6KOdIExhYkVudiDnmoTkuIrlsaTos4fmlpnlpL4iLCJwaWNrX3doZWVsIjoi6KuL6YG45pOHIExhYkVudiB3aGVlbCDmqpTmoYgiLCJzb3VyY2VfZ2l0aHViIjoi5a6J6KOd5L6G5rqQ77yaR2l0SHViIOato+W8j+eJiO+8iHt2ZXJ977yJIiwic291cmNlX3doZWVsIjoi5a6J6KOd5L6G5rqQ77ya5pys5ZywIHdoZWVs77yIe2ZpbGV977yJIiwiZG9uZV9va192ZXIiOiLlronoo53lrozmiJDvvIHlt7Llronoo50gTGFiRW52IHZ7dmVyfeOAgiJ9LCJ6aC1DTiI6eyJsYW5nX25hbWUiOiLnroDkvZPkuK3mlociLCJ0aXRsZSI6IkxhYkVudiDlronoo4XlkJHlr7wiLCJoZWFkaW5nIjoi5qyi6L+O5L2/55SoIExhYkVudiIsImludHJvIjoiTGFiRW52IOS8muWcqOeLrOeri+malOemu+eahOiZmuaLn+eOr+Wig+S4reeuoeeQhuWunumqjOWupCBQeXRob24g5b6u56iL5bqP77yM5peg6ZyA566h55CG5ZGY5p2D6ZmQ77yM5Lmf5LiN5Lya5L+u5pS557O757uf5YWo5bGAIFBBVEjjgIIiLCJzdGF0dXNfY2hlY2tpbmciOiLmraPlnKjmo4Dmn6Xns7vnu5/njq/looMuLi4iLCJzdGF0dXNfcmVhZHkiOiLlt7Llh4blpIflsLHnu6rvvIznvLrlsJHnmoTlt6XlhbflsIblnKjlronoo4Xml7boh6rliqjkuIvovb3jgIIiLCJzdGF0dXNfdXYiOiJ1diDlvJXmk44iLCJzdGF0dXNfcHkiOiJQeXRob24gMy4xMisiLCJzdGF0dXNfZXhpc3RpbmciOiLlt7LmnIkgTGFiRW52Iiwic3RhdHVzX2ZvdW5kIjoi5bey5om+5YiwIiwic3RhdHVzX2F1dG8iOiLlsIboh6rliqjkuIvovb0iLCJzdGF0dXNfbm9uZSI6IuWwmuacquWuieijhSIsInN0YXR1c191cGdyYWRlIjoi5bey5a6J6KOF77yI5L+d55WZ5pWw5o2u77yJIiwiYnRuX2luc3RhbGwiOiLkuIDplK7lronoo4XvvIjmjqjojZDvvIkiLCJidG5fYWR2X3Nob3ciOiLpq5jnuqforr7nva7vvIjkuJPkuJrvvIkgICsiLCJidG5fYWR2X2hpZGUiOiLpq5jnuqforr7nva7vvIjkuJPkuJrvvIkgIC0iLCJidG5fbG9nX3Nob3ciOiLmmL7npLrlrp7ml7bml6Xlv5cgICsiLCJidG5fbG9nX2hpZGUiOiLpmpDol4/lrp7ml7bml6Xlv5cgIC0iLCJsYmxfZGlyIjoi5a6J6KOF5paH5Lu25aS577yaIiwiYnRuX2Jyb3dzZSI6Iua1j+iniC4uLiIsImNoa19jbGkiOiLku4Xlronoo4Xlkb3ku6TooYzlt6XlhbfvvIhDTEnvvIzkuI3lkKvmoYzpnaLnlYzpnaLvvIkiLCJjaGtfc2hvcnRjdXQiOiLliJvlu7rmoYzpnaLkuI7lvIDlp4voj5zljZXlv6vmjbfmlrnlvI/vvIjml6Dpu5HnqpfvvIkiLCJjaGtfcGF0aCI6IuWwhiBsYWJlbnYg5ZG95Luk5Yqg5YWl55So5oi3IFBBVEgiLCJsYmxfdmVyIjoi5oyH5a6a54mI5pys77yI5Y+v6YCJ77yJ77yaIiwibGJsX3doZWVsIjoi5pys5ZywIHdoZWVsIOaWh+S7tu+8iOWPr+mAie+8ie+8miIsImJ0bl93aGVlbCI6IumAieaLqeaWh+S7ti4uLiIsImluc3RhbGxpbmciOiLmraPlnKjlronoo4UgTGFiRW5277yM6K+356iN5YCZLi4uIiwiZG9uZV9vayI6IuWuieijheWujOaIkO+8gUxhYkVudiDlt7Llj6/nq4vljbPkvb/nlKjjgIIiLCJkb25lX2ZhaWwiOiLlronoo4XlpLHotKXvvIzor7flsZXlvIDlrp7ml7bml6Xlv5fmn6XnnIvor6bmg4XjgIIiLCJjaGtfbGF1bmNoIjoi56uL5Y2z5ZCv5YqoIExhYkVudiIsImJ0bl9maW5pc2giOiLlrozmiJAiLCJidG5fY2xvc2UiOiLlhbPpl60iLCJwaWNrX2RpciI6Iuivt+mAieaLqeimgeWuieijhSBMYWJFbnYg55qE5LiK57qn5paH5Lu25aS5IiwicGlja193aGVlbCI6Iuivt+mAieaLqSBMYWJFbnYgd2hlZWwg5paH5Lu2Iiwic291cmNlX2dpdGh1YiI6IuWuieijheadpea6kO+8mkdpdEh1YiDmraPlvI/niYjvvIh7dmVyfe+8iSIsInNvdXJjZV93aGVlbCI6IuWuieijheadpea6kO+8muacrOWcsCB3aGVlbO+8iHtmaWxlfe+8iSIsImRvbmVfb2tfdmVyIjoi5a6J6KOF5a6M5oiQ77yB5bey5a6J6KOFIExhYkVudiB2e3Zlcn3jgIIifSwiamEiOnsibGFuZ19uYW1lIjoi5pel5pys6KqeIiwidGl0bGUiOiJMYWJFbnYg44K744OD44OI44Ki44OD44OXIiwiaGVhZGluZyI6IkxhYkVudiDjgbjjgojjgYbjgZPjgZ0iLCJpbnRybyI6IkxhYkVudiDjga/jgrfjgrnjg4bjg6AgUEFUSCDjgpLlpInmm7TjgZvjgZrnrqHnkIbogIXmqKnpmZDjgoLkuI3opoHjgafjgIHliIbpm6LjgZXjgozjgZ8gUHl0aG9uIOeSsOWig+OBqOODqeODnOeUqOODnuOCpOOCr+ODreOCouODl+ODquOCkueuoeeQhuOBl+OBvuOBmeOAgiIsInN0YXR1c19jaGVja2luZyI6IuOCt+OCueODhuODoOeSsOWig+OCkueiuuiqjeOBl+OBpuOBhOOBvuOBmS4uLiIsInN0YXR1c19yZWFkeSI6IuOCpOODs+OCueODiOODvOODq+OBrua6luWCmeOBjOOBp+OBjeOBvuOBl+OBn+OAguS4jei2s+ODhOODvOODq+OBr+iHquWLleWPluW+l+OBleOCjOOBvuOBmeOAgiIsInN0YXR1c191diI6InV2IOOCqOODs+OCuOODsyIsInN0YXR1c19weSI6IlB5dGhvbiAzLjEyKyIsInN0YXR1c19leGlzdGluZyI6IuaXouWtmOOBriBMYWJFbnYiLCJzdGF0dXNfZm91bmQiOiLmpJzlh7rmuIjjgb8iLCJzdGF0dXNfYXV0byI6IuiHquWLleWPluW+lyIsInN0YXR1c19ub25lIjoi5pyq44Kk44Oz44K544OI44O844OrIiwic3RhdHVzX3VwZ3JhZGUiOiLlsI7lhaXmuIjjgb/vvIjjg4fjg7zjgr/kv53mjIHvvIkiLCJidG5faW5zdGFsbCI6IuODr+ODs+OCr+ODquODg+OCr+OCpOODs+OCueODiOODvOODq++8iOaOqOWlqO+8iSIsImJ0bl9hZHZfc2hvdyI6Iuips+e0sOioreWumu+8iOODl+ODre+8iSAgKyIsImJ0bl9hZHZfaGlkZSI6Iuips+e0sOioreWumu+8iOODl+ODre+8iSAgLSIsImJ0bl9sb2dfc2hvdyI6IuODreOCsOOCkuihqOekuiAgKyIsImJ0bl9sb2dfaGlkZSI6IuODreOCsOOCkumaoOOBmSAgLSIsImxibF9kaXIiOiLjgqTjg7Pjgrnjg4jjg7zjg6vlhYjvvJoiLCJidG5fYnJvd3NlIjoi5Y+C54WnLi4uIiwiY2hrX2NsaSI6IkNMSSDjga7jgb/vvIjjg4fjgrnjgq/jg4jjg4Pjg5cgR1VJIOOBquOBl++8iSIsImNoa19zaG9ydGN1dCI6IuODh+OCueOCr+ODiOODg+ODl+OBqOOCueOCv+ODvOODiOODoeODi+ODpeODvOOBq+S9nOaIkO+8iOOCs+ODs+OCveODvOODq+OBquOBl++8iSIsImNoa19wYXRoIjoi44Om44O844K244O8IFBBVEgg44GrIGxhYmVudiDjgrPjg57jg7Pjg4njgpLov73liqAiLCJsYmxfdmVyIjoi44OQ44O844K444On44Oz5oyH5a6a77yI5Lu75oSP77yJ77yaIiwibGJsX3doZWVsIjoi44Ot44O844Kr44OrIHdoZWVs77yI5Lu75oSP77yJ77yaIiwiYnRuX3doZWVsIjoi6YG45oqeLi4uIiwiaW5zdGFsbGluZyI6IkxhYkVudiDjgpLjgqTjg7Pjgrnjg4jjg7zjg6vjgZfjgabjgYTjgb7jgZkuLi4iLCJkb25lX29rIjoi44Kk44Oz44K544OI44O844Or44GM5a6M5LqG44GX44G+44GX44Gf44CCTGFiRW52IOOCkuWIqeeUqOOBp+OBjeOBvuOBmeOAgiIsImRvbmVfZmFpbCI6IuOCpOODs+OCueODiOODvOODq+OBq+WkseaVl+OBl+OBvuOBl+OBn+OAguODreOCsOOCkuWxlemWi+OBl+OBpueiuuiqjeOBl+OBpuOBj+OBoOOBleOBhOOAgiIsImNoa19sYXVuY2giOiLku4rjgZnjgZAgTGFiRW52IOOCkui1t+WLlSIsImJ0bl9maW5pc2giOiLlrozkuoYiLCJidG5fY2xvc2UiOiLplonjgZjjgosiLCJwaWNrX2RpciI6IkxhYkVudiDjgpLjgqTjg7Pjgrnjg4jjg7zjg6vjgZnjgovopqrjg5Xjgqnjg6vjg4DjgpLpgbjmip7jgZfjgabjgY/jgaDjgZXjgYQiLCJwaWNrX3doZWVsIjoiTGFiRW52IOOBriB3aGVlbCDjg5XjgqHjgqTjg6vjgpLpgbjmip7jgZfjgabjgY/jgaDjgZXjgYQiLCJzb3VyY2VfZ2l0aHViIjoi5Y+W5b6X5YWDOiBHaXRIdWIg5q2j5byP44Oq44Oq44O844K5ICh7dmVyfSkiLCJzb3VyY2Vfd2hlZWwiOiLlj5blvpflhYM6IOODreODvOOCq+ODqyB3aGVlbCAoe2ZpbGV9KSIsImRvbmVfb2tfdmVyIjoi44Kk44Oz44K544OI44O844Or5a6M5LqG77yBTGFiRW52IHZ7dmVyfSDjgpLlsI7lhaXjgZfjgb7jgZfjgZ/jgIIifSwia28iOnsibGFuZ19uYW1lIjoi7ZWc6rWt7Ja0IiwidGl0bGUiOiJMYWJFbnYg7ISk7LmYIOuniOuyleyCrCIsImhlYWRpbmciOiJMYWJFbnbsl5Ag7Jik7IugIOqyg+ydhCDtmZjsmIHtlanri4jri6QiLCJpbnRybyI6IkxhYkVuduuKlCDsi5zsiqTthZwgUEFUSCDrs4Dqsr3snbTrgpgg6rSA66as7J6QIOq2jO2VnCDsl4bsnbQg6rKp66as65CcIFB5dGhvbiDtmZjqsr3qs7wg7Iuk7ZeY7IukIOuniOydtO2BrOuhnCDslbHsnYQg6rSA66as7ZWp64uI64ukLiIsInN0YXR1c19jaGVja2luZyI6IuyLnOyKpO2FnCDtmZjqsr0g7ZmV7J24IOykkS4uLiIsInN0YXR1c19yZWFkeSI6IuyEpOy5mO2VoCDspIDruYTqsIAg65CY7JeI7Iq164uI64ukLiDtlYTsmpTtlZwg64+E6rWs64qUIOyekOuPmeycvOuhnCDri6TsmrTroZzrk5zrkKnri4jri6QuIiwic3RhdHVzX3V2IjoidXYg7JeU7KeEIiwic3RhdHVzX3B5IjoiUHl0aG9uIDMuMTIrIiwic3RhdHVzX2V4aXN0aW5nIjoi6riw7KG0IExhYkVudiIsInN0YXR1c19mb3VuZCI6Iu2ZleyduOuQqCIsInN0YXR1c19hdXRvIjoi7J6Q64+ZIOuLpOyatOuhnOuTnCIsInN0YXR1c19ub25lIjoi66+47ISk7LmYIiwic3RhdHVzX3VwZ3JhZGUiOiLshKTsuZjrkKggKOuNsOydtO2EsCDsnKDsp4ApIiwiYnRuX2luc3RhbGwiOiLsm5DtgbTrpq0g7ISk7LmYICjqtozsnqUpIiwiYnRuX2Fkdl9zaG93Ijoi6rOg6riJIOyEpOyglSAo7KCE66y46rCAKSAgKyIsImJ0bl9hZHZfaGlkZSI6IuqzoOq4iSDshKTsoJUgKOyghOusuOqwgCkgIC0iLCJidG5fbG9nX3Nob3ciOiLsi6Tsi5zqsIQg66Gc6re4IOuztOq4sCAgKyIsImJ0bl9sb2dfaGlkZSI6IuyLpOyLnOqwhCDroZzqt7gg7Iio6riw6riwICAtIiwibGJsX2RpciI6IuyEpOy5mCDtj7TrjZQ6IiwiYnRuX2Jyb3dzZSI6IuywvuyVhOuztOq4sC4uLiIsImNoa19jbGkiOiJDTEkg7KCE7JqpICjrjbDsiqTtgazthrEgR1VJIOygnOyZuCkiLCJjaGtfc2hvcnRjdXQiOiLrsJTtg5Ug7ZmU66m0IOuwjyDsi5zsnpEg66mU64m0IOuwlOuhnCDqsIDquLAg66eM65Ok6riwICjsvZjshpQg7LC9IOyXhuydjCkiLCJjaGtfcGF0aCI6IuyCrOyaqeyekCBQQVRI7JeQIGxhYmVudiDrqoXroLkg7LaU6rCAIiwibGJsX3ZlciI6IuuyhOyghCDqs6DsoJUgKOyEoO2DnSk6IiwibGJsX3doZWVsIjoi66Gc7LusIHdoZWVsICjshKDtg50pOiIsImJ0bl93aGVlbCI6IuyEoO2DnS4uLiIsImluc3RhbGxpbmciOiJMYWJFbnYg7ISk7LmYIOykkeyeheuLiOuLpC4g7J6g7Iuc66eMIOq4sOuLpOumrOyEuOyalC4uLiIsImRvbmVfb2siOiLshKTsuZjqsIAg7JmE66OM65CY7JeI7Iq164uI64ukISBMYWJFbnbrpbwg7IKs7Jqp7ZWgIOyImCDsnojsirXri4jri6QuIiwiZG9uZV9mYWlsIjoi7ISk7LmY7JeQIOyLpO2MqO2WiOyKteuLiOuLpC4g7Iuk7Iuc6rCEIOuhnOq3uOulvCDtjrzss5Ag7ZmV7J247ZWY7IS47JqULiIsImNoa19sYXVuY2giOiLsp4DquIggTGFiRW52IOyLpO2WiSIsImJ0bl9maW5pc2giOiLsmYTro4wiLCJidG5fY2xvc2UiOiLri6vquLAiLCJwaWNrX2RpciI6IkxhYkVuduulvCDshKTsuZjtlaAg7IOB7JyEIO2PtOuNlOulvCDshKDtg53tlZjshLjsmpQiLCJwaWNrX3doZWVsIjoiTGFiRW52IHdoZWVsIO2MjOydvOydhCDshKDtg53tlZjshLjsmpQiLCJzb3VyY2VfZ2l0aHViIjoi7ISk7LmYIOyGjOyKpDogR2l0SHViIOygleyLnSDrprTrpqzsiqQgKHt2ZXJ9KSIsInNvdXJjZV93aGVlbCI6IuyEpOy5mCDshozsiqQ6IOuhnOy7rCB3aGVlbCAoe2ZpbGV9KSIsImRvbmVfb2tfdmVyIjoi7ISk7LmYIOyZhOujjCEgTGFiRW52IHZ7dmVyfSDsnbQo6rCAKSDshKTsuZjrkJjsl4jsirXri4jri6QuIn0sImRlIjp7ImxhbmdfbmFtZSI6IkRldXRzY2giLCJ0aXRsZSI6IkxhYkVudi1TZXR1cCIsImhlYWRpbmciOiJXaWxsa29tbWVuIGJlaSBMYWJFbnYiLCJpbnRybyI6IkxhYkVudiB2ZXJ3YWx0ZXQgaXNvbGllcnRlIFB5dGhvbi1VbWdlYnVuZ2VuIHVuZCBMYWJvci1NaWtyby1BcHBzIG9obmUgQWRtaW5yZWNodGUgdW5kIG9obmUgw4RuZGVydW5nIGRlcyBTeXN0ZW0tUEFUSC4iLCJzdGF0dXNfY2hlY2tpbmciOiJTeXN0ZW11bWdlYnVuZyB3aXJkIGdlcHLDvGZ0Li4uIiwic3RhdHVzX3JlYWR5IjoiQmVyZWl0IHp1ciBJbnN0YWxsYXRpb24uIEZlaGxlbmRlIFdlcmt6ZXVnZSB3ZXJkZW4gYXV0b21hdGlzY2ggZ2VsYWRlbi4iLCJzdGF0dXNfdXYiOiJ1di1FbmdpbmUiLCJzdGF0dXNfcHkiOiJQeXRob24gMy4xMisiLCJzdGF0dXNfZXhpc3RpbmciOiJWb3JoYW5kZW5lcyBMYWJFbnYiLCJzdGF0dXNfZm91bmQiOiJHZWZ1bmRlbiIsInN0YXR1c19hdXRvIjoiV2lyZCBnZWxhZGVuIiwic3RhdHVzX25vbmUiOiJOaWNodCBpbnN0YWxsaWVydCIsInN0YXR1c191cGdyYWRlIjoiSW5zdGFsbGllcnQgKERhdGVuIGJsZWliZW4pIiwiYnRuX2luc3RhbGwiOiJFaW4tS2xpY2stSW5zdGFsbGF0aW9uIChFbXBmb2hsZW4pIiwiYnRuX2Fkdl9zaG93IjoiRXJ3ZWl0ZXJ0ZSBFaW5zdGVsbHVuZ2VuIChQcm8pICArIiwiYnRuX2Fkdl9oaWRlIjoiRXJ3ZWl0ZXJ0ZSBFaW5zdGVsbHVuZ2VuIChQcm8pICAtIiwiYnRuX2xvZ19zaG93IjoiTGl2ZS1Qcm90b2tvbGwgemVpZ2VuICArIiwiYnRuX2xvZ19oaWRlIjoiTGl2ZS1Qcm90b2tvbGwgYXVzYmxlbmRlbiAgLSIsImxibF9kaXIiOiJJbnN0YWxsYXRpb25zb3JkbmVyOiIsImJ0bl9icm93c2UiOiJEdXJjaHN1Y2hlbi4uLiIsImNoa19jbGkiOiJOdXIgQ0xJIChvaG5lIERlc2t0b3AtR1VJKSIsImNoa19zaG9ydGN1dCI6IkRlc2t0b3AtIHVuZCBTdGFydG1lbsO8LVZlcmtuw7xwZnVuZ2VuIGVyc3RlbGxlbiAob2huZSBLb25zb2xlKSIsImNoa19wYXRoIjoibGFiZW52IHp1bSBCZW51dHplci1QQVRIIGhpbnp1ZsO8Z2VuIiwibGJsX3ZlciI6IlZlcnNpb24gZmVzdGxlZ2VuIChvcHRpb25hbCk6IiwibGJsX3doZWVsIjoiTG9rYWxlcyBXaGVlbCAob3B0aW9uYWwpOiIsImJ0bl93aGVlbCI6IlfDpGhsZW4uLi4iLCJpbnN0YWxsaW5nIjoiTGFiRW52IHdpcmQgaW5zdGFsbGllcnQsIGJpdHRlIHdhcnRlbi4uLiIsImRvbmVfb2siOiJJbnN0YWxsYXRpb24gYWJnZXNjaGxvc3NlbiEgTGFiRW52IGlzdCBlaW5zYXR6YmVyZWl0LiIsImRvbmVfZmFpbCI6Ikluc3RhbGxhdGlvbiBmZWhsZ2VzY2hsYWdlbi4gw5ZmZm5lbiBTaWUgZGFzIFByb3Rva29sbCBmw7xyIERldGFpbHMuIiwiY2hrX2xhdW5jaCI6IkxhYkVudiBqZXR6dCBzdGFydGVuIiwiYnRuX2ZpbmlzaCI6IkZlcnRpZyIsImJ0bl9jbG9zZSI6IlNjaGxpZcOfZW4iLCJwaWNrX2RpciI6IsOcYmVyZ2VvcmRuZXRlbiBPcmRuZXIgZsO8ciBMYWJFbnYgd8OkaGxlbiIsInBpY2tfd2hlZWwiOiJMYWJFbnYtV2hlZWwtRGF0ZWkgd8OkaGxlbiIsInNvdXJjZV9naXRodWIiOiJRdWVsbGU6IEdpdEh1Yi1SZWxlYXNlICh7dmVyfSkiLCJzb3VyY2Vfd2hlZWwiOiJRdWVsbGU6IExva2FsZXMgV2hlZWwgKHtmaWxlfSkiLCJkb25lX29rX3ZlciI6Ikluc3RhbGxhdGlvbiBhYmdlc2NobG9zc2VuISBMYWJFbnYgdnt2ZXJ9IHd1cmRlIGluc3RhbGxpZXJ0LiJ9LCJmciI6eyJsYW5nX25hbWUiOiJGcmFuw6dhaXMiLCJ0aXRsZSI6Ikluc3RhbGxhdGlvbiBkZSBMYWJFbnYiLCJoZWFkaW5nIjoiQmllbnZlbnVlIGRhbnMgTGFiRW52IiwiaW50cm8iOiJMYWJFbnYgZ8OocmUgZGVzIGVudmlyb25uZW1lbnRzIFB5dGhvbiBpc29sw6lzIGV0IGRlcyBtaWNyby1hcHBzIHNhbnMgbW9kaWZpZXIgbGUgUEFUSCBzeXN0w6htZSBuaSBleGlnZXIgZGUgZHJvaXRzIGFkbWluLiIsInN0YXR1c19jaGVja2luZyI6IlbDqXJpZmljYXRpb24gZGUgbCdlbnZpcm9ubmVtZW50Li4uIiwic3RhdHVzX3JlYWR5IjoiUHLDqnQgw6AgaW5zdGFsbGVyLiBMZXMgb3V0aWxzIG1hbnF1YW50cyBzZXJvbnQgdMOpbMOpY2hhcmfDqXMgYXV0b21hdGlxdWVtZW50LiIsInN0YXR1c191diI6Ik1vdGV1ciB1diIsInN0YXR1c19weSI6IlB5dGhvbiAzLjEyKyIsInN0YXR1c19leGlzdGluZyI6IkxhYkVudiBleGlzdGFudCIsInN0YXR1c19mb3VuZCI6IkTDqXRlY3TDqSIsInN0YXR1c19hdXRvIjoiVMOpbMOpY2hhcmdlbWVudCBhdXRvIiwic3RhdHVzX25vbmUiOiJOb24gaW5zdGFsbMOpIiwic3RhdHVzX3VwZ3JhZGUiOiJJbnN0YWxsw6kgKGRvbm7DqWVzIGdhcmTDqWVzKSIsImJ0bl9pbnN0YWxsIjoiSW5zdGFsbGF0aW9uIGVuIHVuIGNsaWMgKFJlY29tbWFuZMOpKSIsImJ0bl9hZHZfc2hvdyI6IlBhcmFtw6h0cmVzIGF2YW5jw6lzIChQcm8pICArIiwiYnRuX2Fkdl9oaWRlIjoiUGFyYW3DqHRyZXMgYXZhbmPDqXMgKFBybykgIC0iLCJidG5fbG9nX3Nob3ciOiJBZmZpY2hlciBsZSBqb3VybmFsICArIiwiYnRuX2xvZ19oaWRlIjoiTWFzcXVlciBsZSBqb3VybmFsICAtIiwibGJsX2RpciI6IkRvc3NpZXIgZCdpbnN0YWxsYXRpb24gOiIsImJ0bl9icm93c2UiOiJQYXJjb3VyaXIuLi4iLCJjaGtfY2xpIjoiQ0xJIHVuaXF1ZW1lbnQgKHNhbnMgaW50ZXJmYWNlIGdyYXBoaXF1ZSkiLCJjaGtfc2hvcnRjdXQiOiJDcsOpZXIgbGVzIHJhY2NvdXJjaXMgQnVyZWF1IGV0IG1lbnUgRMOpbWFycmVyIChzYW5zIGNvbnNvbGUpIiwiY2hrX3BhdGgiOiJBam91dGVyIGxhYmVudiBhdSBQQVRIIHV0aWxpc2F0ZXVyIiwibGJsX3ZlciI6IlZlcnNpb24gKG9wdGlvbm5lbCkgOiIsImxibF93aGVlbCI6IldoZWVsIGxvY2FsIChvcHRpb25uZWwpIDoiLCJidG5fd2hlZWwiOiJDaG9pc2lyLi4uIiwiaW5zdGFsbGluZyI6Ikluc3RhbGxhdGlvbiBkZSBMYWJFbnYgZW4gY291cnMuLi4iLCJkb25lX29rIjoiSW5zdGFsbGF0aW9uIHRlcm1pbsOpZSAhIExhYkVudiBlc3QgcHLDqnQgw6AgbCdlbXBsb2kuIiwiZG9uZV9mYWlsIjoiw4ljaGVjIGRlIGwnaW5zdGFsbGF0aW9uLiBEw6l2ZWxvcHBleiBsZSBqb3VybmFsIHBvdXIgcGx1cyBkZSBkw6l0YWlscy4iLCJjaGtfbGF1bmNoIjoiTGFuY2VyIExhYkVudiBtYWludGVuYW50IiwiYnRuX2ZpbmlzaCI6IlRlcm1pbmVyIiwiYnRuX2Nsb3NlIjoiRmVybWVyIiwicGlja19kaXIiOiJTw6lsZWN0aW9ubmV6IGxlIGRvc3NpZXIgcGFyZW50IHBvdXIgTGFiRW52IiwicGlja193aGVlbCI6IlPDqWxlY3Rpb25uZXogbGUgZmljaGllciB3aGVlbCBMYWJFbnYiLCJzb3VyY2VfZ2l0aHViIjoiU291cmNlIDogdmVyc2lvbiBHaXRIdWIgKHt2ZXJ9KSIsInNvdXJjZV93aGVlbCI6IlNvdXJjZSA6IHdoZWVsIGxvY2FsICh7ZmlsZX0pIiwiZG9uZV9va192ZXIiOiJJbnN0YWxsYXRpb24gdGVybWluw6llICEgTGFiRW52IHZ7dmVyfSBlc3QgaW5zdGFsbMOpLiJ9fQ=='
::WIZ::$all = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64)) | ConvertFrom-Json
::WIZ::$script:langOrder = @('en','zh-TW','zh-CN','ja','ko','de','fr')
::WIZ::function Resolve-InitLang([string]$Override) {
::WIZ::  if ($Override -and ($script:langOrder -contains $Override)) { return $Override }
::WIZ::  $c = [Globalization.CultureInfo]::CurrentUICulture.Name
::WIZ::  if ($c -match '^(zh-TW|zh-HK|zh-MO)' -or $c -match '-Hant') { return 'zh-TW' }
::WIZ::  if ($c -match '^(zh-CN|zh-SG)' -or $c -match '-Hans' -or $c -like 'zh*') { return 'zh-CN' }
::WIZ::  if ($c -like 'ja*') { return 'ja' }
::WIZ::  if ($c -like 'ko*') { return 'ko' }
::WIZ::  if ($c -like 'de*') { return 'de' }
::WIZ::  if ($c -like 'fr*') { return 'fr' }
::WIZ::  return 'en'
::WIZ::}
::WIZ::$script:langKey = Resolve-InitLang $Lang
::WIZ::$script:T = $all.$($script:langKey)
::WIZ::$script:state = 'ready'
::WIZ::$script:installedVer = ''
::WIZ::$defaultDir = Join-Path $env:LOCALAPPDATA 'LabEnv'
::WIZ::$script:proc = $null
::WIZ::$script:logFile = $null
::WIZ::$script:logPos = [long]0
::WIZ::$script:advOpen = $false
::WIZ::$script:logOpen = $false
::WIZ::$script:finished = $false
::WIZ::$script:succeeded = $false
::WIZ::$form = New-Object System.Windows.Forms.Form
::WIZ::$form.StartPosition = 'CenterScreen'
::WIZ::$form.FormBorderStyle = 'FixedDialog'
::WIZ::$form.MaximizeBox = $false
::WIZ::$form.TopMost = $true
::WIZ::$form.AutoScaleMode = 'Font'
::WIZ::$form.ClientSize = New-Object System.Drawing.Size(560, 320)
::WIZ::$titleFont = New-Object System.Drawing.Font('Segoe UI', 14, [System.Drawing.FontStyle]::Bold)
::WIZ::$lblTitle = New-Object System.Windows.Forms.Label
::WIZ::$lblTitle.Font = $titleFont
::WIZ::$lblTitle.SetBounds(22, 18, 372, 30)
::WIZ::$cmbLang = New-Object System.Windows.Forms.ComboBox
::WIZ::$cmbLang.DropDownStyle = 'DropDownList'
::WIZ::$cmbLang.SetBounds(404, 20, 134, 26)
::WIZ::foreach ($code in $script:langOrder) { [void]$cmbLang.Items.Add($all.$code.lang_name) }
::WIZ::$cmbLang.SelectedIndex = [array]::IndexOf($script:langOrder, $script:langKey)
::WIZ::$lblIntro = New-Object System.Windows.Forms.Label
::WIZ::$lblIntro.SetBounds(22, 52, 516, 40)
::WIZ::$haveUv = $null -ne (Get-Command uv -ErrorAction SilentlyContinue)
::WIZ::$havePy = $null -ne (Get-Command py -ErrorAction SilentlyContinue)
::WIZ::$haveLe = Test-Path (Join-Path $defaultDir 'manager_active_slot.json')
::WIZ::$lblInv = New-Object System.Windows.Forms.Label
::WIZ::$lblInv.SetBounds(22, 100, 516, 22)
::WIZ::$lblInv.ForeColor = [System.Drawing.Color]::DimGray
::WIZ::$lblSource = New-Object System.Windows.Forms.Label
::WIZ::$lblSource.SetBounds(22, 120, 516, 20)
::WIZ::$lblSource.ForeColor = [System.Drawing.Color]::DarkSlateBlue
::WIZ::$lblStatus = New-Object System.Windows.Forms.Label
::WIZ::$lblStatus.SetBounds(22, 144, 516, 22)
::WIZ::$prog = New-Object System.Windows.Forms.ProgressBar
::WIZ::$prog.SetBounds(22, 170, 516, 18); $prog.Style = 'Blocks'; $prog.Value = 0
::WIZ::$btnInstall = New-Object System.Windows.Forms.Button
::WIZ::$btnInstall.SetBounds(22, 198, 516, 44)
::WIZ::$btnInstall.Font = New-Object System.Drawing.Font('Segoe UI', 10, [System.Drawing.FontStyle]::Bold)
::WIZ::$chkLaunch = New-Object System.Windows.Forms.CheckBox
::WIZ::$chkLaunch.Checked = $true; $chkLaunch.Visible = $false
::WIZ::$chkLaunch.SetBounds(22, 248, 320, 24)
::WIZ::$btnAdv = New-Object System.Windows.Forms.Button
::WIZ::$btnAdv.SetBounds(22, 278, 210, 28)
::WIZ::$btnLog = New-Object System.Windows.Forms.Button
::WIZ::$btnLog.SetBounds(242, 278, 160, 28)
::WIZ::$btnFinish = New-Object System.Windows.Forms.Button
::WIZ::$btnFinish.SetBounds(428, 278, 110, 28)
::WIZ::$pnlAdv = New-Object System.Windows.Forms.Panel
::WIZ::$pnlAdv.SetBounds(22, 318, 516, 166); $pnlAdv.Visible = $false; $pnlAdv.BorderStyle = 'FixedSingle'
::WIZ::$lblDir = New-Object System.Windows.Forms.Label; $lblDir.SetBounds(10, 12, 130, 22)
::WIZ::$txtDir = New-Object System.Windows.Forms.TextBox; $txtDir.Text = $defaultDir; $txtDir.SetBounds(142, 10, 276, 24)
::WIZ::$btnDir = New-Object System.Windows.Forms.Button; $btnDir.SetBounds(424, 9, 80, 25)
::WIZ::$chkCli = New-Object System.Windows.Forms.CheckBox; $chkCli.SetBounds(12, 42, 480, 22)
::WIZ::$chkShortcut = New-Object System.Windows.Forms.CheckBox; $chkShortcut.Checked = $true; $chkShortcut.SetBounds(12, 66, 480, 22)
::WIZ::$chkPath = New-Object System.Windows.Forms.CheckBox; $chkPath.Checked = $true; $chkPath.SetBounds(12, 90, 480, 22)
::WIZ::$lblVer = New-Object System.Windows.Forms.Label; $lblVer.SetBounds(10, 118, 130, 22)
::WIZ::$txtVer = New-Object System.Windows.Forms.TextBox; $txtVer.SetBounds(142, 115, 110, 24)
::WIZ::$lblWhl = New-Object System.Windows.Forms.Label; $lblWhl.SetBounds(10, 142, 130, 20)
::WIZ::$txtWhl = New-Object System.Windows.Forms.TextBox; $txtWhl.SetBounds(142, 139, 276, 22)
::WIZ::$btnWhl = New-Object System.Windows.Forms.Button; $btnWhl.SetBounds(424, 138, 80, 24)
::WIZ::$pnlAdv.Controls.AddRange(@($lblDir,$txtDir,$btnDir,$chkCli,$chkShortcut,$chkPath,$lblVer,$txtVer,$lblWhl,$txtWhl,$btnWhl))
::WIZ::$txtLog = New-Object System.Windows.Forms.TextBox
::WIZ::$txtLog.Multiline = $true; $txtLog.ReadOnly = $true; $txtLog.ScrollBars = 'Vertical'
::WIZ::$txtLog.Font = New-Object System.Drawing.Font('Consolas', 8.5)
::WIZ::$txtLog.Visible = $false
::WIZ::$form.Controls.AddRange(@($lblTitle,$cmbLang,$lblIntro,$lblInv,$lblSource,$lblStatus,$prog,$btnInstall,$chkLaunch,$btnAdv,$btnLog,$btnFinish,$pnlAdv,$txtLog))
::WIZ::function Apply-Language {
::WIZ::  $t = $script:T
::WIZ::  $form.Text = $t.title
::WIZ::  $lblTitle.Text = $t.heading
::WIZ::  $lblIntro.Text = $t.intro
::WIZ::  $uvText = if ($haveUv) { $t.status_found } else { $t.status_auto }
::WIZ::  $pyText = if ($havePy) { $t.status_found } else { $t.status_auto }
::WIZ::  $leText = if ($haveLe) { $t.status_upgrade } else { $t.status_none }
::WIZ::  $lblInv.Text = ($t.status_uv + ': ' + $uvText + '   |   ' + $t.status_py + ': ' + $pyText + '   |   ' + $t.status_existing + ': ' + $leText)
::WIZ::  $whl = $txtWhl.Text.Trim()
::WIZ::  $pin = $txtVer.Text.Trim()
::WIZ::  if ($whl) { $lblSource.Text = $t.source_wheel.Replace('{file}', [IO.Path]::GetFileName($whl)) }
::WIZ::  elseif ($pin) { $lblSource.Text = $t.source_github.Replace('{ver}', 'v' + $pin.TrimStart('v')) }
::WIZ::  else { $lblSource.Text = $t.source_github.Replace('{ver}', 'latest') }
::WIZ::  if ($script:state -eq 'installing') { $lblStatus.Text = $t.installing }
::WIZ::  elseif ($script:state -eq 'ok') { if ($script:installedVer) { $lblStatus.Text = $t.done_ok_ver.Replace('{ver}', $script:installedVer) } else { $lblStatus.Text = $t.done_ok } }
::WIZ::  elseif ($script:state -eq 'fail') { $lblStatus.Text = $t.done_fail }
::WIZ::  else { $lblStatus.Text = $t.status_ready }
::WIZ::  $btnInstall.Text = $t.btn_install
::WIZ::  $chkLaunch.Text = $t.chk_launch
::WIZ::  $btnAdv.Text = if ($script:advOpen) { $t.btn_adv_hide } else { $t.btn_adv_show }
::WIZ::  $btnLog.Text = if ($script:logOpen) { $t.btn_log_hide } else { $t.btn_log_show }
::WIZ::  $btnFinish.Text = if ($script:succeeded) { $t.btn_finish } else { $t.btn_close }
::WIZ::  $lblDir.Text = $t.lbl_dir
::WIZ::  $btnDir.Text = $t.btn_browse
::WIZ::  $chkCli.Text = $t.chk_cli
::WIZ::  $chkShortcut.Text = $t.chk_shortcut
::WIZ::  $chkPath.Text = $t.chk_path
::WIZ::  $lblVer.Text = $t.lbl_ver
::WIZ::  $lblWhl.Text = $t.lbl_wheel
::WIZ::  $btnWhl.Text = $t.btn_wheel
::WIZ::}
::WIZ::function Update-Layout {
::WIZ::  $y = 318
::WIZ::  if ($script:advOpen) { $pnlAdv.Top = $y; $pnlAdv.Visible = $true; $y += 176 } else { $pnlAdv.Visible = $false }
::WIZ::  if ($script:logOpen) { $txtLog.SetBounds(22, $y, 516, 170); $txtLog.Visible = $true; $y += 180 } else { $txtLog.Visible = $false }
::WIZ::  $form.ClientSize = New-Object System.Drawing.Size(560, $y)
::WIZ::}
::WIZ::$txtWhl.Add_TextChanged({ Apply-Language })
::WIZ::$txtVer.Add_TextChanged({ Apply-Language })
::WIZ::$cmbLang.Add_SelectedIndexChanged({
::WIZ::  $idx = $cmbLang.SelectedIndex
::WIZ::  if ($idx -ge 0 -and $idx -lt $script:langOrder.Count) {
::WIZ::    $script:langKey = $script:langOrder[$idx]
::WIZ::    $script:T = $all.$($script:langKey)
::WIZ::    Apply-Language
::WIZ::  }
::WIZ::})
::WIZ::$btnAdv.Add_Click({ $script:advOpen = -not $script:advOpen; $btnAdv.Text = if ($script:advOpen) { $script:T.btn_adv_hide } else { $script:T.btn_adv_show }; Update-Layout })
::WIZ::$btnLog.Add_Click({ $script:logOpen = -not $script:logOpen; $btnLog.Text = if ($script:logOpen) { $script:T.btn_log_hide } else { $script:T.btn_log_show }; Update-Layout })
::WIZ::$btnDir.Add_Click({ $d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description = $script:T.pick_dir; if ($d.ShowDialog($form) -eq 'OK') { $txtDir.Text = Join-Path $d.SelectedPath 'LabEnv' } })
::WIZ::$btnWhl.Add_Click({ $d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = $script:T.pick_wheel; $d.Filter = 'Python wheel (*.whl)|*.whl|All files (*.*)|*.*'; if ($d.ShowDialog($form) -eq 'OK') { $txtWhl.Text = $d.FileName } })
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
::WIZ::      $script:state = 'ok'
::WIZ::      try {
::WIZ::        $ptrPath = Join-Path $txtDir.Text.Trim() 'manager_active_slot.json'
::WIZ::        if (Test-Path $ptrPath) { $ptr = Get-Content -LiteralPath $ptrPath -Raw -Encoding UTF8 | ConvertFrom-Json; if ($ptr.active_version) { $script:installedVer = [string]$ptr.active_version } }
::WIZ::      } catch {}
::WIZ::      $chkLaunch.Visible = (-not $chkCli.Checked)
::WIZ::    } else {
::WIZ::      $script:state = 'fail'
::WIZ::      $script:logOpen = $true; Update-Layout
::WIZ::      $btnInstall.Enabled = $true
::WIZ::    }
::WIZ::    Apply-Language
::WIZ::    $btnFinish.Enabled = $true
::WIZ::    $script:proc = $null
::WIZ::  }
::WIZ::})
::WIZ::$btnInstall.Add_Click({
::WIZ::  $btnInstall.Enabled = $false; $btnFinish.Enabled = $false
::WIZ::  $script:state = 'installing'; Apply-Language
::WIZ::  $prog.Style = 'Marquee'; $prog.MarqueeAnimationSpeed = 25
::WIZ::  $argsList = @(('"' + $Installer + '"'), '/Y', '/DIR', ('"' + $txtDir.Text.Trim() + '"'), '/LANG', $script:langKey)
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
::WIZ::Apply-Language
::WIZ::[void]$form.ShowDialog()
::WIZ::exit 0
