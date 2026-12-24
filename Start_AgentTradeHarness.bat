@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "%~dp0run.py" dashboard --port 8585 --reload
    goto :eof
)

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0run.py" dashboard --port 8585 --reload
    goto :eof
)

python "%~dp0run.py" dashboard --port 8585 --reload
