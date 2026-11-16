@echo off
cd /d %~dp0

rem --- find Python 3.10+ (py launcher) ---
set PYV=
for %%v in (3.13 3.12 3.11 3.10) do (
  if not defined PYV ( py -%%v -c "import sys" >nul 2>nul && set PYV=%%v )
)
if not defined PYV (
  echo [!] Python 3.10 or newer was not found. Only Python 3.8 is installed.
  echo     Run this, then open a NEW terminal and run setup.bat again:
  echo     winget install -e --id Python.Python.3.12
  exit /b 1
)
echo Using Python %PYV%

rem --- remove old venv if it is older than 3.10 ---
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" || (
    echo Removing old Python 3.8 venv...
    rmdir /s /q .venv
  )
)
if not exist .venv\Scripts\python.exe py -%PYV% -m venv .venv

.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt || exit /b 1
if not exist .env copy .env.example .env
echo.
echo Done. Put your OpenAI key in .env, then run: run.bat
