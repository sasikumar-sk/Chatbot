@echo off
setlocal
cd /d "%~dp0"
echo Starting Takeda Data Product Agent...

where python >nul 2>&1
if errorlevel 1 (
 echo ERROR: Python was not found. Install Python 3.11+ and select "Add Python to PATH".
 pause
 exit /b 1
)
where node >nul 2>&1
if errorlevel 1 (
 echo ERROR: Node.js was not found. Install Node.js and npm.
 pause
 exit /b 1
)

if not exist "backend\.venv\Scripts\python.exe" (
 echo Creating Python virtual environment...
 python -m venv backend\.venv
 if errorlevel 1 (echo ERROR: Could not create venv.&pause&exit /b 1)
)

if not exist "backend\.venv\Scripts\pip.exe" (
 echo ERROR: Virtual environment pip is missing.&pause&exit /b 1
)
backend\.venv\Scripts\python.exe -m pip show fastapi >nul 2>&1
if errorlevel 1 (
 echo Installing backend dependencies...
 backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
 if errorlevel 1 (echo ERROR: Backend dependency installation failed.&pause&exit /b 1)
)

if not exist "frontend\node_modules" (
 echo Installing frontend dependencies...
 pushd frontend
 call npm install
 if errorlevel 1 (popd&echo ERROR: Frontend dependency installation failed.&pause&exit /b 1)
 popd
)

echo Starting backend on http://localhost:8000
start "Takeda Backend" /D "%~dp0backend" cmd /k ".venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"

echo Starting frontend on http://localhost:5173
start "Takeda Frontend" /D "%~dp0frontend" cmd /k "npm run dev"

echo.
echo Frontend: http://localhost:5173
echo Backend:  http://localhost:8000
echo Swagger:  http://localhost:8000/docs
echo.
echo Keep this window open or close it; backend and frontend open in separate terminals.
pause
