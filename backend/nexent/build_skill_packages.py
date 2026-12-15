"""Build Nexent-compatible ZIP uploads from the maintained Skill sources."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SKILLS = ROOT / "skills"
DIST = ROOT / "dist"
AGENT_BUNDLE = ROOT / "pathology_document_review.zip"
BUNDLE_SKILL_PATH = "skills/pathology-document-verification.zip"


def skill_name(skill_file: Path) -> str:
    content = skill_file.read_text(encoding="utf-8")
    match = re.search(r"(?m)^name:\s*([a-z0-9-]+)\s*$", content.split("---", 2)[1])
    if not match:
        raise ValueError(f"Skill frontmatter name is missing: {skill_file}")
    name = match.group(1)
    if name != skill_file.parent.name:
        raise ValueError(f"Skill folder and frontmatter differ: {skill_file}")
    return name


def zip_skill(skill_file: Path) -> bytes:
    name = skill_name(skill_file)
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for source in sorted(skill_file.parent.glob("*.md")):
            if source.is_file():
                archive.write(source, f"{name}/{source.name}")
    return payload.getvalue()


def build_skill_uploads() -> list[Path]:
    DIST.mkdir(exist_ok=True)
    skill_dist = DIST / "skills"
    skill_dist.mkdir(exist_ok=True)
    built = []
    for skill_file in sorted(SKILLS.glob("*/SKILL.md")):
        name = skill_name(skill_file)
        destination = skill_dist / f"{name}.zip"
        destination.write_bytes(zip_skill(skill_file))
        built.append(destination)
    if not built:
        raise ValueError(f"No Skills found under {SKILLS}")
    return built


def build_current_document_review_bundle() -> Path:
    if not AGENT_BUNDLE.is_file():
        raise FileNotFoundError(AGENT_BUNDLE)
    destination = DIST / "pathology_document_review_current.zip"
    replacement = zip_skill(SKILLS / "pathology-document-verification" / "SKILL.md")
    with zipfile.ZipFile(AGENT_BUNDLE) as source, zipfile.ZipFile(
        destination, "w", compression=zipfile.ZIP_DEFLATED,
    ) as output:
        names = set(source.namelist())
        if BUNDLE_SKILL_PATH not in names or "agent.json" not in names:
            raise ValueError("The Nexent agent export has an unexpected structure")
        for item in source.infolist():
            data = replacement if item.filename == BUNDLE_SKILL_PATH else source.read(item.filename)
            output.writestr(item, data)
    return destination


def validate_packages(packages: list[Path], agent_bundle: Path) -> None:
    expected = {path.stem for path in packages}
    if len(expected) != len(packages):
        raise ValueError("Duplicate Skill package names")
    for package in packages:
        with zipfile.ZipFile(package) as archive:
            entries = archive.namelist()
            expected_entries = [
                f"{package.stem}/{path.name}"
                for path in sorted((SKILLS / package.stem).glob("*.md")) if path.is_file()
            ]
            if entries != expected_entries:
                raise ValueError(f"Unexpected Skill archive layout: {package}")
            if f"{package.stem}/SKILL.md" not in entries or not archive.read(
                f"{package.stem}/SKILL.md"
            ).startswith(b"---\nname:"):
                raise ValueError(f"Invalid Skill frontmatter: {package}")
    with zipfile.ZipFile(agent_bundle) as archive:
        with zipfile.ZipFile(io.BytesIO(archive.read(BUNDLE_SKILL_PATH))) as skill_archive:
            body = skill_archive.read("pathology-document-verification/SKILL.md")
            current = (SKILLS / "pathology-document-verification" / "SKILL.md").read_bytes()
            if body != current:
                raise ValueError("The agent bundle contains a stale document-verification Skill")


def main() -> None:
    packages = build_skill_uploads()
    agent_bundle = build_current_document_review_bundle()
    validate_packages(packages, agent_bundle)
    print(f"Built {len(packages)} Skill uploads and refreshed the document-review bundle:")
    for path in [*packages, agent_bundle]:
        print(path.relative_to(ROOT))


if __name__ == "__main__":
    main()
