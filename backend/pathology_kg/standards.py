"""FHIR R4 concepts corresponding to the supported pathology evidence fields."""

FHIR_VERSION = "4.0.1"
FHIR_BASE = "https://hl7.org/fhir/R4/"
STANDARD_ALIGNMENT_VERSION = "pathology-ontology-alignment/2"

# These are semantic correspondences. Local identifiers still live in their issuing namespace.
ALIGNMENTS = {
    "nodes": {
        "slide": ("specimen", "Specimen"),
        "block": ("specimen", "Specimen"),
        "sample": ("specimen", "Specimen"),
        "report": ("diagnosticreport", "DiagnosticReport"),
    },
    "relations": {
        "slide_from_block": ("specimen", "Specimen.parent"),
        "block_from_sample": ("specimen", "Specimen.parent"),
        "report_based_on_sample": ("diagnosticreport", "DiagnosticReport.specimen"),
    },
    "fields": {
        "origin_org": ("organization", "Organization.identifier"),
        "origin_accession": ("specimen", "Specimen.accessionIdentifier"),
        "receiving_accession": ("specimen", "Specimen.accessionIdentifier"),
        "origin_block": ("specimen", "Specimen.identifier"),
        "receiving_org": ("organization", "Organization.identifier"),
        "receiving_slide": ("specimen", "Specimen.identifier"),
        "transfer_ref": ("documentreference", "DocumentReference.identifier"),
    },
}


def standard_reference(category: str, key: str) -> dict | None:
    target = ALIGNMENTS[category].get(key)
    if target is None:
        return None
    resource, element = target
    url = f"{FHIR_BASE}{resource}.html"
    if "." in element:
        url = f"{FHIR_BASE}{resource}-definitions.html#{element}"
    return {
        "system": "HL7 FHIR",
        "version": FHIR_VERSION,
        "alignment_version": STANDARD_ALIGNMENT_VERSION,
        "element": element,
        "url": url,
    }
