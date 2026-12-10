@echo off
rem Lance le test d'une semaine (prix reels, ordres SIMULES). Double-clic pour demarrer.
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python -m cryptobot test-semaine --source public --jours 7
pause
