@echo off
chcp 65001 >nul
title Installazione Motore Sciame
set "DIR=%USERPROFILE%\SciameMotore"
set "REPO=https://raw.githubusercontent.com/sciameaff/sciame-motore/main"
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
set "PATH=%PATH%;%LOCALAPPDATA%\Microsoft\WinGet\Links;%LOCALAPPDATA%\Programs\Ollama;%LOCALAPPDATA%\Programs\Python\Python312"
if not exist "%DIR%" mkdir "%DIR%"
cd /d "%DIR%"
echo.
echo ==== MOTORE SCIAME: installazione (non chiudere questa finestra) ====
echo.
echo [1/7] Ollama (modello AI locale)...
winget install -e --id Ollama.Ollama --silent --accept-source-agreements --accept-package-agreements
echo [2/7] Python 3.12...
if not exist "%PY%" winget install -e --id Python.Python.3.12 --scope user --silent --accept-source-agreements --accept-package-agreements
echo [3/7] FFmpeg (video)...
winget install -e --id Gyan.FFmpeg --silent --accept-source-agreements --accept-package-agreements
echo [4/7] Scarico il Motore...
powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri '%REPO%/motore.py' -OutFile 'motore.py'; Invoke-WebRequest -UseBasicParsing -Uri '%REPO%/avvia-motore.bat' -OutFile 'avvia-motore.bat'"
echo [5/7] Librerie Python...
"%PY%" -m pip install --upgrade pip >nul
"%PY%" -m pip install requests pillow pyttsx3
echo [6/7] Modello AI locale qwen2.5:7b (circa 4,7 GB, ci vuole un po')...
start "" /min ollama serve
timeout /t 5 >nul
ollama pull qwen2.5:7b
echo [7/7] Avvio automatico con Windows...
copy /y "%DIR%\avvia-motore.bat" "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\SciameMotore.bat" >nul
if exist "%DIR%\config.json" goto :configok
powershell -NoProfile -Command "$j = [ordered]@{gemini_api_key='INCOLLA_QUI_LA_CHIAVE'; ollama_model='qwen2.5:7b'; pausa_secondi=20}; $j | ConvertTo-Json | Set-Content -Encoding UTF8 -Path $env:USERPROFILE\SciameMotore\config.json"
:configok
echo.
echo ==== FATTO! Ora si apre config.json: incolla la chiave Gemini al posto di INCOLLA_QUI_LA_CHIAVE, salva e chiudi. ====
notepad "%DIR%\config.json"
call "%DIR%\avvia-motore.bat"
echo Il Motore Sciame e' partito. Puoi chiudere questa finestra.
pause
