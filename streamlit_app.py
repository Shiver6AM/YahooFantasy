"""Entry point under Streamlit Community Cloud's default name; runs app.py."""
import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).with_name("app.py")), run_name="__main__")
