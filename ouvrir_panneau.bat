@echo off
rem Ouvre le panneau des curseurs dans le navigateur (http://127.0.0.1:8765).
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python -m cryptobot panneau
pause
