# Takeda Data Product Agent

Local chatbot-first POC for dataset discovery and metadata governance. Persistence is JSON-only; integrations run in simulated mode.

## Prerequisites
- Windows 10/11
- Python 3.11+ (3.15 supported)
- Node.js 20+ and npm

## Start
Double-click `start.bat`, or run it from Command Prompt. The script creates `backend\.venv`, installs missing dependencies, and starts both services.

Local URLs:
- Application: http://localhost:5173
- Backend: http://localhost:8000
- Swagger: http://localhost:8000/docs
- Health: http://localhost:8000/api/health

The POC uses demo user `alex.morgan` / role `Data Steward`; no password is required.

## Demo scenarios
- "Discover datasets"
- "I want to onboard Customer Master"
- "Show existing metadata gaps"
- "Show approvals"
- "Show integrations"

Approvals can be approved or rejected on the Approvals & Tasks page. Integration executions are labeled SIMULATED.

## JSON persistence
Application records are stored under `backend/data/*.json`. Writes are atomic and file locking is used. If a JSON file is malformed, the store creates a `.corrupt.json` backup and initializes an empty array.

## Live integrations
Copy `backend/.env.example` to `backend/.env` and provide approved endpoint and credential settings for a deployment. This POC's adapters remain simulated and do not call external systems.

## Troubleshooting
- If a port is occupied, stop the process using that port and rerun `start.bat`.
- Check the separate Backend and Frontend terminal windows.
- If npm dependencies change, run `cd frontend && npm install`.
- If Python dependencies change, run `backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt`.
