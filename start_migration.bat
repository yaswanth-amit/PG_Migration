@echo off
REM ===========================================================================
REM  TPM Data Migration - set up (first time only) and open the page.
REM
REM    start_migration.bat             set up if needed, then open the page
REM    start_migration.bat passwords   change the sign-in passwords
REM    start_migration.bat check       only check Python, packages and the ODBC driver (no page)
REM ===========================================================================
setlocal EnableExtensions
cd /d "%~dp0"
title TPM Data Migration

set "ARG=%~1"
set "VERSION="
if exist "VERSION" set /p VERSION=<VERSION

echo ===================================================
echo   TPM Data Migration   v%VERSION%
echo ===================================================
echo.

REM ---- 1. Python 3.11 or newer (installed for this user when it is missing) -----
set "PY_CMD="
call :find_python

if defined PY_CMD goto have_python
echo [1/4] Python 3.11 or newer was not found on this PC.
call :install_python
if errorlevel 1 goto python_manual
call :find_python
if defined PY_CMD goto have_python
echo Python was installed, but this window cannot see it yet.
echo Close this window and start this file again.
echo.
pause
exit /b 1

:python_manual
echo.
echo [ERROR] Python 3.11 or newer is needed and was not installed.
echo.
echo   Install it from https://www.python.org/downloads/
echo   and tick "Add python.exe to PATH" in the installer. Then start this file again.
echo   (No internet? Put python-%PY_VER%-%PY_ARCH%.exe in a folder called installers next to this file.)
echo.
pause
exit /b 1

:have_python
echo [1/4] Python found:
%PY_CMD% --version
echo.
%PY_CMD% launcher.py pathcheck

REM ---- 2. Virtual environment in the folder venv (made with the Python found above) ----
set "VPY=%~dp0venv\Scripts\python.exe"
if not exist "%VPY%" goto make_venv
"%VPY%" --version >nul 2>&1
if not errorlevel 1 goto venv_ok
echo The folder venv is damaged, for example the PC was changed. Making it again ...
rmdir /s /q "%~dp0venv"

:make_venv
echo [2/4] Creating the virtual environment in the folder venv ...
%PY_CMD% -m venv "%~dp0venv"
if errorlevel 1 goto venv_failed
goto venv_ok

:venv_failed
echo [ERROR] The virtual environment could not be created.
echo.
pause
exit /b 1

:venv_ok

REM ---- 3. Packages (installed only when something is missing or requirements.txt changed) ----
set "NEED_INSTALL="
if not exist "venv\requirements.installed" set "NEED_INSTALL=1"
if not defined NEED_INSTALL fc /b requirements.txt venv\requirements.installed >nul 2>&1
if not defined NEED_INSTALL if errorlevel 1 set "NEED_INSTALL=1"
if not defined NEED_INSTALL "%VPY%" -c "import polars, pandas, pyodbc, psycopg, yaml, streamlit" >nul 2>&1
if not defined NEED_INSTALL if errorlevel 1 set "NEED_INSTALL=1"

if defined NEED_INSTALL goto install_packages
echo [3/4] Packages are ready.
echo.
goto packages_ok

:install_packages
echo [3/4] Installing packages. The first time this takes a few minutes ...
set "PIP_OPTIONS=--disable-pip-version-check --quiet"
if exist "wheels" set "PIP_OPTIONS=%PIP_OPTIONS% --no-index --find-links wheels"
"%VPY%" -m pip install %PIP_OPTIONS% -r requirements.txt > "%~dp0venv\pip_install.log" 2>&1
if errorlevel 1 goto install_failed
copy /y requirements.txt venv\requirements.installed >nul
echo Done.
echo.
goto packages_ok

:install_failed
echo.
findstr /c:"WinError 206" /c:"too long" "%~dp0venv\pip_install.log" >nul 2>&1
if not errorlevel 1 goto long_path
echo [ERROR] The packages could not be installed. The last lines of pip said:
echo.
"%VPY%" -c "import sys; print(''.join(open(sys.argv[1], errors='replace').readlines()[-12:]))" "%~dp0venv\pip_install.log"
echo   The first start needs internet access. On a PC without internet, put the package
echo   files (wheels) in a folder called wheels next to this file and start again.
echo.
pause
exit /b 1

:long_path
echo [ERROR] This folder is too deep for Windows: a file name in a package went over the
echo   260 character limit. Do one of these, then start this file again:
echo     - move this whole folder to a short path, for example C:\PG_migration
echo     - or ask IT to turn on "Win32 long paths" in Windows
echo   (The half-made folder venv is repaired by itself on the next start.)
echo.
pause
exit /b 1

:packages_ok

REM ---- 4. SQL Server ODBC driver (a hint only) ---------------------------------
echo [4/4] Checking the SQL Server ODBC driver ...
"%VPY%" launcher.py odbc
echo.

if /i "%ARG%"=="check" goto check_done

REM ---- Sign-in passwords: asked only for a role that has none yet ---------------
if /i "%ARG%"=="passwords" goto change_passwords
"%VPY%" launcher.py passwords
goto start_page

:change_passwords
"%VPY%" launcher.py passwords --reset
echo.
echo Passwords updated.
pause
exit /b 0

:check_done
echo Check finished: this PC is ready. Start start_migration.bat to open the page.
exit /b 0

REM ---- Open the page -------------------------------------------------------------
:start_page
echo ---------------------------------------------------
echo   The page opens in your browser: http://localhost:8501
echo   Leave this window open while you work.
echo   Close it, or press Ctrl+C, to stop the page.
echo ---------------------------------------------------
echo.
"%VPY%" -m streamlit run ui_app.py --server.address localhost --browser.gatherUsageStats false
if errorlevel 1 (
    echo.
    echo [ERROR] The page stopped with an error. Read the lines above.
)
pause
exit /b 0

REM ---- :find_python   sets PY_CMD to the first Python 3.11 or newer it finds -------
:find_python
call :try py -3
if not defined PY_CMD call :try python
if not defined PY_CMD for %%V in (314 313 312 311) do if not defined PY_CMD if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" call :try "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if not defined PY_CMD for %%V in (314 313 312 311) do if not defined PY_CMD if exist "%ProgramFiles%\Python%%V\python.exe" call :try "%ProgramFiles%\Python%%V\python.exe"
exit /b 0

REM ---- :install_python   asks, then installs Python for this user only (no admin needed).
REM      The installer adds Python to the user's PATH. It comes from the folder installers
REM      if the file is there, otherwise it is downloaded from python.org and its digital
REM      signature (Python Software Foundation) is checked before it runs.
:install_python
set "PY_VER=3.13.14"
set "PY_ARCH=amd64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PY_ARCH=arm64"
set "PY_EXE=python-%PY_VER%-%PY_ARCH%.exe"
set "PY_URL=https://www.python.org/ftp/python/%PY_VER%/%PY_EXE%"
set "PY_FILE="
set "PY_DOWNLOADED="
if exist "%~dp0installers\%PY_EXE%" set "PY_FILE=%~dp0installers\%PY_EXE%"

echo.
echo   Python %PY_VER% can be installed for you now, for your Windows user only.
echo   It is added to your PATH. No administrator rights are needed.
set "ANSWER=Y"
set /p "ANSWER=  Install it now? [Y/n] "
if /i "%ANSWER%"=="n" exit /b 1
if /i "%ANSWER%"=="no" exit /b 1
if defined PY_FILE goto py_check_signature

set "PY_FILE=%TEMP%\%PY_EXE%"
set "PY_DOWNLOADED=1"
echo   Downloading %PY_URL% ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri $env:PY_URL -OutFile $env:PY_FILE } catch { Write-Host ('  ' + $_.Exception.Message); exit 1 }"
if errorlevel 1 goto py_failed

:py_check_signature
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = Get-AuthenticodeSignature -LiteralPath $env:PY_FILE; if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notlike '*Python Software Foundation*') { Write-Host '  The installer is not signed by the Python Software Foundation. It was not run.'; exit 1 }"
if errorlevel 1 goto py_failed

echo   Installing Python %PY_VER% ... this takes a minute.
start /wait "" "%PY_FILE%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_pip=1 Include_test=0 Include_doc=0 Shortcuts=0
if errorlevel 1 goto py_failed
if defined PY_DOWNLOADED del /q "%PY_FILE%" >nul 2>&1
echo   Python %PY_VER% is installed and added to your PATH.
echo.
exit /b 0

:py_failed
if defined PY_DOWNLOADED del /q "%PY_FILE%" >nul 2>&1
echo   Python could not be installed automatically.
exit /b 1

REM ---- :try <python command>   sets PY_CMD when that Python is 3.11 or newer ------
:try
%1 %2 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set PY_CMD=%1 %2
exit /b 0
