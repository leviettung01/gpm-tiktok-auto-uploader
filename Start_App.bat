@echo off
title GPM TikTok Shop Auto Uploader Pro
cd /d "%~dp0"
echo Starting GPM TikTok Shop Auto Uploader Pro...
python "%~dp0run_app.py" --mode desktop
if errorlevel 1 pause
