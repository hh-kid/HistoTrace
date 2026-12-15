"""Exchange a short-lived, minimized document verification snapshot with Nexent."""

import json
import re
import secrets
import time
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from app.db import SessionLocal
from app.public_case_mcp import PUBLIC_DATA

TOOL = "read_document_review_evidence"
COMPARE_TOOL = "query_document_review_relations"
GRAPH_TOOL = "query_document_review_graph"
DECISION_TOOL = "validate_document_review_decision"
directory = PUBLIC_DATA / "document-runs"
ticket_lifetime = 150


def ticket_path(ticket: str) -> Path:
    return directory / sha256(ticket.encode("ascii")).hexdigest()


def publish_evidence(case_id, account_id, grant_at, evidence: dict) -> str:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = time.time()
    for path in directory.iterdir():
        if not re.fullmatch(r"[a-f0-9]{64}", path.name):
            continue
        try:
            if path.stat().st_mtime < now - ticket_lifetime:
                path.unlink()
        except FileNotFoundError:
            pass
    ticket = secrets.token_hex(32)
    with ticket_path(ticket).open("x", encoding="utf-8") as file:
        json.dump({
            "case_id": str(case_id), "account_id": str(account_id), "grant_at": grant_at.isoformat(),
            "expires_at": now + ticket_lifetime, "evidence": evidence,
        }, file, ensure_ascii=False)
    return ticket


def read_evidence(ticket: str) -> dict:
    if not re.fullmatch(r"[a-f0-9]{64}", ticket):
        return {"status": "evidence_unavailable"}
    from app.case_agent_reviews import doctor_grant_at

    try:
        with ticket_path(ticket).open(encoding="utf-8") as file:
            snapshot = json.load(file)
        if snapshot["expires_at"] <= time.time():
            return {"status": "evidence_unavailable"}
        with SessionLocal() as db:
            grant = doctor_grant_at(db, UUID(snapshot["case_id"]), UUID(snapshot["account_id"]), "doctor")
        if grant is not None and grant.isoformat() == snapshot["grant_at"]:
            return {"status": "ok", **snapshot["evidence"]}
    except (ValueError, OSError):
        pass
    return {"status": "evidence_unavailable"}


def read_manifest(ticket: str) -> dict:
    snapshot = read_evidence(ticket)
    if snapshot["status"] != "ok":
        return snapshot
    return {"status": "ok", **snapshot["manifest"]}


def read_relations(ticket: str, relation_refs: list[str]) -> dict:
    snapshot = read_evidence(ticket)
    if snapshot["status"] != "ok":
        return snapshot
    operands = snapshot["operands"]
    if not relation_refs or len(relation_refs) > 4 or len(set(relation_refs)) != len(relation_refs):
        return {"status": "invalid_relation_selection"}
    if any(ref not in operands for ref in relation_refs):
        return {"status": "invalid_relation_selection"}
    return {"status": "ok", "comparisons": {ref: operands[ref] for ref in relation_refs}}


def read_graph(ticket: str) -> dict:
    snapshot = read_evidence(ticket)
    if snapshot["status"] != "ok":
        return snapshot
    if "graph" not in snapshot:
        return {"status": "graph_unavailable"}
    return {"status": "ok", **snapshot["graph"]}


def validate_decision(ticket: str, candidate: dict) -> dict:
    snapshot = read_evidence(ticket)
    if snapshot["status"] != "ok":
        return snapshot
    expected = snapshot.get("decision_contract")
    if not isinstance(expected, dict):
        return {"status": "decision_unavailable"}
    if not isinstance(candidate, dict):
        return {"status": "invalid_candidate", "accepted": False, "mismatch_fields": []}

    mismatch_fields = sorted(
        key for key in expected.keys() | candidate.keys()
        if expected.get(key) != candidate.get(key)
    )
    return {
        "status": "ok",
        "accepted": not mismatch_fields,
        "mismatch_fields": mismatch_fields,
        "decision": expected,
    }
