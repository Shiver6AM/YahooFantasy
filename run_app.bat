@echo off
REM Double-click to start the fantasy hockey app (Windows).
cd /d "%~dp0"
if not exist .venv (
  echo First run: creating Python environment...
  py -3 -m venv .venv || python -m venv .venv
  call .venv\Scripts\activate.bat
  python -m pip install --upgrade pip
  pip install -r requirements.txt
) else (
  call .venv\Scripts\activate.bat
)
python -m streamlit run app.py
