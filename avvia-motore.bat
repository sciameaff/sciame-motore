@echo off
set "DIR=%USERPROFILE%\SciameMotore"
set "PATH=%PATH%;%LOCALAPPDATA%\Microsoft\WinGet\Links;%LOCALAPPDATA%\Programs\Ollama;%LOCALAPPDATA%\Programs\Python\Python312"
tasklist /fi "imagename eq ollama.exe" | find /i "ollama.exe" >nul || start "" /min ollama serve
cd /d "%DIR%"
start "Motore Sciame" /min "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" "%DIR%\motore.py"
