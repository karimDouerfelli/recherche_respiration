@echo off
cd /d "%~dp0"
echo Flashage du firmware canal sur HJ2 (sonde J-Link branchee, balise alimentee)...
echo.
powershell -NoProfile -Command "python -u flash_canal.py HJ2 2>&1 | Tee-Object -FilePath flash_canal_HJ2.log"
echo.
echo Termine. Le resultat est aussi enregistre dans flash_canal_HJ2.log
pause
