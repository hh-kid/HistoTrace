"""Run against a unique local PostgreSQL schema and a temporary mailbox."""
import os
import re
import secrets
import subprocess
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url

root = Path(__file__).resolve().parents[1]
backend = root / "backend"
sys.path.insert(0, str(backend))
url = make_url(dotenv_values(backend / ".env")["PATHOLOGY_DATABASE_URL"])
assert url.host == "127.0.0.1" and url.port == 55432 and url.database == "pathology"
schema = "account_qa_" + uuid4().hex
engine = create_engine(url, hide_parameters=True)


def exercise(directory):
    os.environ.update(
        PATHOLOGY_DATABASE_URL=url.update_query_dict({"options": "-csearch_path=" + schema}).render_as_string(hide_password=False),
        PATHOLOGY_CASE_DOCUMENT_DIR=directory, PATHOLOGY_EMAIL_MODE="local",
    )
    def module(*args):
        subprocess.run([sys.executable, "-m", *args], cwd=backend, check=True)
    module("alembic", "upgrade", "head")
    from app import email_delivery
    from app.main import app
    email_delivery.local_mailbox = Path(directory) / "mail"
    with TestClient(app) as client:
        def request(method, path, user=None, expected=200, **kw):
            headers = {"Authorization": "Bearer " + user} if user else {}
            r = client.request(method, "/api/v1" + path, headers=headers, **kw)
            assert r.status_code == expected, (method, path, r.status_code)
            if r.content:
                return r.json() if "json" in r.headers["content-type"] else r.content

        def login(role):
            result = request("POST", "/auth/login", json=credentials[role])
            return result["access_token"]

        credentials = {}
        for role in ("patient", "applicant", "admin"):
            email = role + "@example.com"
            credentials[role] = dict(email=email, password=secrets.token_urlsafe(24))
            request("POST", "/auth/register", expected=201, json=credentials[role])
            request("POST", "/auth/email-verification/send-code", expected=202, json=dict(email=email))
            messages = [BytesParser(policy=policy.default).parsebytes(p.read_bytes())
                        for p in email_delivery.local_mailbox.glob("*.eml")]
            mail, = [msg for msg in messages if msg["To"] == email]
            code = re.search(r"\b[0-9]{6}\b", mail.get_content())[0]
            request("POST", "/auth/email-verification/verify", expected=204, json=dict(email=email, code=code))
        print("PASS registration and local email verification x3")
        module("app.create_admin", credentials["admin"]["email"])
        patient, applicant, admin = map(login, credentials)
        application = request("POST", "/doctor-applications", applicant, 201, json=dict(
            full_name="QA Doctor", hospital="QA Hospital", department="Pathology", license_number="QA-01"))
        applications = request("GET", "/admin/doctor-applications", admin)
        assert applications[0]["id"] == application["id"]
        request("POST", "/admin/doctor-applications/" + application["id"] + "/review", admin,
                json={"decision": "approved"})
        doctor = login("applicant")
        for role, user in [("patient", patient), ("admin", admin), ("doctor", doctor)]:
            request("GET", "/" + role + "/workbench", user)
        print("PASS doctor application, approval, login and three workbenches")
        case = request("POST", "/cases", patient, 201, json=dict(
            review_reason="Public image QC", original_hospital="GDC", visit_date="2026-12-01"))
        base = "/cases/" + case["id"]
        profile, = request("GET", base + "/doctors", patient)
        request("POST", base + "/doctor-grants", patient, json={"doctor_id": profile["doctor_id"]})
        sample = dict(source_hospital="GDC", sample_number="QA-01")
        request("POST", base + "/samples", patient, 201, json=sample)
        image = root / "outputs/gdc-pathology-public/TCGA-BRCA/TCGA-A8-A075/slide-preview.png"
        doc = request("POST", base + "/documents", patient, 201, data=dict(**sample, document_type="slide_image"),
                      files={"file": (image.name, image.read_bytes(), "image/png")})
        path = base + "/documents/" + doc["id"]
        assert request("GET", path + "/sample-matches", doctor)["status"] == "matched"
        assert request("GET", base + "/documents", doctor)[0]["analysis_status"] == "not_analyzed"
        qc = path + "/versions/1/slide-quality"
        result = request("POST", qc + "?scale=downsampled", doctor)
        assert result["file_version"]["document_id"] == doc["id"]
        assert request("GET", qc + "?scale=downsampled", doctor) == result
        overlay = request("GET", qc + "/artifacts/overlay?scale=downsampled", doctor)
        assert overlay.startswith(b"\x89PNG")
        print("PASS GDC preview upload, sample match, patch QC and PNG overlay", len(overlay))
        handoff = request("POST", base + "/handoffs", patient, 201)
        assert handoff["snapshot"]["documents"][0]["extraction_provenance"] == "not_extracted"
        assert request("POST", base + "/handoffs", doctor)["version"] == 1
        assert request("GET", base + "/handoffs/1/pdf", doctor).startswith(b"%PDF-")
        request("DELETE", base + "/doctor-grants/" + profile["doctor_id"], patient, 204)
        assert request("GET", "/cases", doctor) == []
        request("GET", base + "/handoffs/1/pdf", doctor, 404)
        request("GET", "/admin/case-audit-events", admin)
        for user in (patient, doctor, admin):
            request("POST", "/auth/logout", user, 204)
        print("PASS version reuse, PDF, revocation, audit and logout")


if __name__ == "__main__":
    with engine.begin() as db:
        db.exec_driver_sql("CREATE SCHEMA " + schema)
    try:
        with TemporaryDirectory(dir=sys.argv[1], prefix="accounts-") as tmp:
            exercise(tmp)
    finally:
        with engine.begin() as db:
            db.exec_driver_sql("DROP SCHEMA " + schema + " CASCADE")
