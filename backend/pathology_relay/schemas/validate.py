"""Validate pipeline JSON against the checked-in schema."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema

SCHEMA_PATH = Path(__file__).with_name("pipeline.schema.json")
SCHEMA_11_PATH = Path(__file__).with_name("pipeline-1.1.schema.json")
SCHEMA_12_PATH = Path(__file__).with_name("pipeline-1.2.schema.json")


def validate_document(document: dict[str, Any]) -> None:
    version = document.get("schema_version")
    if version == "1.2.0":
        path = SCHEMA_12_PATH
    elif version == "1.1.0":
        path = SCHEMA_11_PATH
    else:
        path = SCHEMA_PATH
    schema = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.validate(document, schema)
