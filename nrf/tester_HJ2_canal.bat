@echo off
cd /d "%~dp0"
echo Test Bluetooth de la balise HJ2 (environ 2 min 30)...
echo.
powershell -NoProfile -Command "python -u test_canal.py HJ2 2>&1 | Tee-Object -FilePath test_canal_HJ2.log"
echo.
echo Termine. Le resultat est aussi enregistre dans test_canal_HJ2.log
pause
