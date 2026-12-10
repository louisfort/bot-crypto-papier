@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo TEST EN DIRECT EN PAPIER - aucun ordre reel, aucun compte, aucune cle.
echo Laisser cette fenetre ouverte et le PC allume (mise en veille desactivee).
echo Arret : fermer la fenetre, ou creer un fichier nomme STOP dans ce dossier.
if not exist config\config.yaml python -m cryptobot init
python -m cryptobot direct --jours 60
pause
