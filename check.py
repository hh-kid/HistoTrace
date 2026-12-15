"""Offline checks for the submitted source distribution. Run with the backend venv."""
import ast
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
BACK = ROOT / "backend"
NEX = BACK / "nexent"
WEB = ROOT / "outputs/pathology-v3-integration"
os.environ["PATHOLOGY_DATABASE_URL"] = "postgresql+psycopg://localhost:1/offline"
os.environ["PATHOLOGY_EMAIL_CODE_SECRET"] = secrets.token_hex(32)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True
sys.path[:0] = [str(WEB), str(BACK)]

def load(f):
    return json.loads(f.read_text(encoding="utf-8-sig"))

def check():
    manifest = ROOT / "SHA256SUMS.txt"
    if manifest.exists():
        for row in manifest.read_text("utf-8").splitlines():
            digest, path = row.split("  ", 1)
            if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest:
                raise ValueError("Source changed: " + path)
    for base in ("backend", "outputs", "work"):
        for p in (ROOT / base).rglob("*.py"):
            if not set(p.parts).intersection({".venv", "node_modules", "__pycache__"}):
                ast.parse(p.read_text("utf-8-sig"), filename=p.name)
    from serve import app
    from fastapi.testclient import TestClient
    from app.public_case_mcp import create_app
    from nexent.build_skill_packages import validate_packages

    with TestClient(app) as client:
        for path in ["/", "/patient/", "/doctor.html", "/admin.html", "/openapi.json"]:
            assert client.get(path).status_code == 200, path
        print("Web UI OK. OpenAPI paths:",len(app.openapi()["paths"]))
    workflow = load(NEX / "workflows/pathology-agent-workflows.json")
    source = ast.parse((BACK / "app/public_case_mcp.py").read_text("utf-8"))
    tools = {node.name for node in ast.walk(source) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and any(isinstance(z, ast.Call) and getattr(z.func, "attr", "") == "tool" for z in node.decorator_list)}
    assert tools == {x["name"] for x in workflow["mcp_tools"]}, tools
    create_app(None, secrets.token_hex(32), "127.0.0.1:8021")
    packs = sorted((NEX / "dist/skills").glob("*.zip"))
    validate_packages(packs, NEX / "dist/pathology_document_review_current.zip")
    for f in packs:
        with zipfile.ZipFile(f) as z:
            assert z.testzip() is None
            for p in z.namelist():
                assert z.read(p) == (NEX / "skills" / p).read_bytes()
    assert len(packs) == len(list((NEX / "skills").glob("*/SKILL.md"))) == 10
    print("Tools:",len(tools),"Skills:",len(packs),"Agent roles:",len(workflow["agents"]))
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],cwd=BACK, check=True)
    evaluation = ROOT / "outputs/跨院本体映射评测"
    with tempfile.TemporaryDirectory() as td:
        report = Path(td) / "metrics.json"
        subprocess.run([sys.executable, str(evaluation/"evaluate.py"), "--output", str(report)],cwd=ROOT, check=True,stdout=subprocess.DEVNULL)
        result = load(report)
        baseline = load(evaluation / "results.json")
        assert result["fixture_sha256"] == baseline["fixture_sha256"]
        for key in ("field_summary","path_summary","handover_row_match","path_decision_classification"):
            assert result[key] == baseline[key], key
        print("Ontology evaluation: field, path, row and classification metrics match archived results.")
    print("Offline checks passed.")
if __name__ == "__main__":
    check()

