@echo off
title Install Dependencies - GPM TikTok Auto Uploader
cd /d "%~dp0"
echo Installing Python packages from requirements.txt...
python -m pip install -r "%~dp0requirements.txt"
echo.
echo Done! You can now run Start_App.bat
pause
