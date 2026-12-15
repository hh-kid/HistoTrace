"""Index approved GDC registration facts in an existing Nexent knowledge base."""

import argparse
import getpass
import http.cookiejar
import json
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.nexent_review import capture_evidence, gdc_file_id, gdc_registration_source, registration_claims
from app.public_case_mcp import PUBLIC_DATA, approved_scopes, registration_path


def documents():
    for scope in approved_scopes():
        snapshot = capture_evidence(scope)
        claims, conflict = registration_claims(scope, snapshot.inventory, snapshot.registration)
        report = next(asset for asset in scope.assets if asset.role == "pathology_report")
        slide = next(asset for asset in scope.assets if asset.role == "slide_image")
        source = gdc_registration_source(
            snapshot.registration["case_id"], expanded=registration_path(scope).parent != PUBLIC_DATA,
        )
        title = f"{scope.case_code} GDC 病理登记证据"
        content = "\n".join((
            title,
            f"报告：{gdc_file_id(str(report.source_url))}，登记样本：{claims['sample_code']}。",
            f"组织材料：{claims['portion_code']}，切片：{claims['slide_code']}。",
            f"切片图像原始登记：{gdc_file_id(str(slide.source_url))}。",
            "组织材料与切片编号对应段：" + ("有差异，待人工复核。" if conflict else "一致。"),
            "报告与切片共享登记样本。报告正文与该切片的直接对应关系待人工复核。",
            f"GDC 登记来源：{source}",
        ))
        yield {
            "filename": f"{scope.case_code}-gdc-registration.md",
            "path_or_url": source,
            "source_type": "url",
            "file_size": len(content.encode()),
            "content": content,
            "metadata": {"title": title, "languages": ["zh"], "process_source": "NCI GDC registration"},
        }


def sync(index: str, email: str, password: str) -> None:
    client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(path, body=None):
        request = Request(
            "http://localhost:3000/api" + path,
            headers={"Content-Type": "application/json"},
            data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
        )
        try:
            with client.open(request, timeout=120) as response:
                return json.load(response)
        except HTTPError as error:
            raise RuntimeError(f"Nexent {path}: HTTP {error.code}") from None

    request("/user/signin", {"email": email, "password": password})
    endpoint = "/indices/" + quote(index, safe="")
    entries = list(documents())
    present = {row["path_or_url"] for row in request(endpoint + "/files")["files"] if row["chunk_count"]}
    pending = [entry for entry in entries if entry["path_or_url"] not in present]
    for start in range(0, len(pending), 10):
        batch = pending[start:start + 10]
        response = request(endpoint + "/documents", batch)
        if not response["success"] or response["total_indexed"] != len(batch):
            raise RuntimeError(f"Nexent indexed {response['total_indexed']} of {len(batch)} entries")
        print(f"Indexed {start + len(batch)} of {len(pending)} new entries", flush=True)
    indexed = {row["path_or_url"] for row in request(endpoint + "/files")["files"] if row["chunk_count"]}
    missing = {entry["path_or_url"] for entry in entries} - indexed
    if missing:
        raise RuntimeError(f"Index is missing {len(missing)} registered cases")
    print(f"Verified {len(entries)} cohort entries in Nexent; added {len(pending)}.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index")
    parser.add_argument("email")
    args = parser.parse_args()
    sync(args.index, args.email, getpass.getpass("Nexent password: "))
