"""Screen parsed text before it can leave the machine."""

from __future__ import annotations

import re

EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)")
SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
DOB = re.compile(
    r"\b(?:date of birth|d\.o\.b\.|dob)\b\s*[:#-]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
    re.I,
)
PATIENT_NAME = re.compile(
    r"\bpatient(?:'s)?\s+name\b\s*[:#-]?\s*(?!\[?\s*(?:redacted|removed|none|n/?a)\b)([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)",
    re.I,
)
MRN = re.compile(
    r"\b(?:mrn|medical record(?: number)?)\b[ \t]*[:#-]?[ \t]*(?=\S*\d)([A-Z0-9-]{4,})",
    re.I,
)
REDACTION = re.compile(r"redact|withheld|\*{3,}|x{3,}", re.I)


def scan_text(text: str) -> dict:
    findings = []
    for label, pattern in (
        ("email", EMAIL),
        ("phone", PHONE),
        ("ssn", SSN),
        ("date_of_birth", DOB),
        ("patient_name", PATIENT_NAME),
        ("mrn", MRN),
    ):
        for match in pattern.finditer(text or ""):
            snippet = match.group(0)
            if REDACTION.search(snippet):
                continue
            findings.append({"kind": label, "snippet": _mask(snippet)})
    return {
        "external_transfer_allowed": not findings,
        "finding_count": len(findings),
        "findings": findings[:20],
        "policy": (
            "Direct identifiers block any external model call. "
            "TCGA barcodes and institution names are not treated as patient identifiers."
        ),
    }


def _mask(value: str) -> str:
    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) <= 4:
        return "***"
    return compact[:2] + "***" + compact[-2:]
