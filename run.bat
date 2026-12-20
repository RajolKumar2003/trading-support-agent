@echo off
REM One-click start on Windows: creates a virtual env on first run, then starts the server.
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
if not exist .env copy .env.example .env
echo Open http://127.0.0.1:8000 in your browser
.venv\Scripts\python -m uvicorn app.main:app --reload
