"""Import the versioned pathology standards into an existing Nexent knowledge base."""

import argparse
import getpass
import http.cookiejar
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener

CORPUS = Path(__file__).resolve().parents[1] / "nexent" / "knowledge" / "pathology-standards.json"


def documents():
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    for entry in corpus["entries"]:
        content = "\n".join((
            f"{entry['id']} {entry['title']}",
            f"{entry['source']} · {entry['section']}",
            f"原文释义：{entry['interpretation']}",
            f"项目复核规则：{entry['application']}",
        ))
        yield {
            "filename": f"{entry['id']}.md",
            "path_or_url": f"urn:pathology-standard:{corpus['version']}:{entry['id']}",
            "source_type": "url",
            "file_size": len(content.encode()),
            "content": content,
            "metadata": {
                "title": entry["id"] + " " + entry["title"],
                "languages": ["zh", "en"],
                "process_source": corpus["version"],
                "canonical_url": entry["url"],
                "standard_id": entry["id"],
            },
        }


def sync(index, email, password):
    client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(path, body=None):
        encoded = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        request = Request("http://127.0.0.1:3000/api" + path, data=encoded,
                          headers={"Content-Type": "application/json"})
        with client.open(request, timeout=90) as response:
            return json.load(response)

    call("/user/signin", {"email": email, "password": password})
    endpoint = "/indices/" + quote(index, safe="")

    def indexed():
        return {row["path_or_url"] for row in call(endpoint + "/files")["files"] if row["chunk_count"]}

    entries = list(documents())
    present = indexed()
    pending = [entry for entry in entries if entry["path_or_url"] not in present]
    if pending:
        result = call(endpoint + "/documents", pending)
        if not result["success"] or result["total_indexed"] != len(pending):
            raise RuntimeError(f"Nexent indexed {result['total_indexed']} of {len(pending)} entries")
    if {entry["path_or_url"] for entry in entries} - indexed():
        raise RuntimeError("Some standards have no indexed chunks")
    print(f"Verified {len(entries)} standards, added {len(pending)}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index")
    parser.add_argument("email")
    args = parser.parse_args()
    sync(args.index, args.email, getpass.getpass("Nexent password: "))
