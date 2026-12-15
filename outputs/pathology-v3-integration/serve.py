from pathlib import Path
import sys

from fastapi.staticfiles import StaticFiles

directory = Path(__file__).resolve().parent
sys.path.insert(0, str(directory.parents[1] / "backend"))

from app.main import app

app.mount("/", StaticFiles(directory=directory / "public", html=True), name="pathology-workbench")
