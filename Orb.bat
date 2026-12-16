@echo off
rem Starts the Orb desktop app from source. The first run installs the required Python packages.
set "HERE=%~dp0"
set "VENV=%HERE%pc\.venv"
if not exist "%VENV%\Scripts\pythonw.exe" (
    echo First run: setting up the Python environment...
    set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    if not exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=py -3"
    call %%PY%% -m venv "%VENV%" || (echo Python not found. Please install Python 3.12. & pause & exit /b 1)
    "%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -r "%HERE%pc\requirements.txt" || (pause & exit /b 1)
)
start "" "%VENV%\Scripts\pythonw.exe" "%HERE%pc\orb.py"
