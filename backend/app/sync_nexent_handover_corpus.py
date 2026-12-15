"""Idempotently sync the project's internal handover corpus into Nexent.

The source files stay in their E: drive corpus directory. This command sends
their UTF-8 text to Nexent and writes a SHA-256 manifest beside the source.
Every imported record is explicitly scoped as internal test material.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import getpass
import hashlib
import http.cookiejar
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener


DEFAULT_CORPUS = Path(__file__).resolve().parents[1] / "nexent" / "knowledge" / "handover"
DEFAULT_API = "http://127.0.0.1:3000/api"
DEFAULT_INDEX_ID = ""
MANIFEST_NAME = "nexent-corpus-manifest.json"
ALLOWED_SOURCE_MARKERS = ("内部合成", "内部构造", "内部测试")


class SyncError(RuntimeError):
    """Safe-to-display synchronization error without response credentials."""


@dataclass(frozen=True)
class CorpusDocument:
    path: Path
    content: str
    source_uri: str
    sha256: str
    size_bytes: int


def load_corpus(corpus: Path) -> list[CorpusDocument]:
    if not corpus.is_dir():
        raise SyncError(f"语料目录不存在：{corpus}")

    paths = sorted(path for path in corpus.glob("*.txt") if path.is_file())
    if not paths:
        raise SyncError(f"目录中没有 .txt 语料：{corpus}")

    documents: list[CorpusDocument] = []
    for path in paths:
        raw = path.read_bytes()
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise SyncError(f"语料不是有效 UTF-8：{path.name}") from None

        if not content.strip():
            raise SyncError(f"语料为空：{path.name}")
        if not any(marker in content for marker in ALLOWED_SOURCE_MARKERS):
            raise SyncError(
                f"语料未声明内部资料范围，拒绝导入：{path.name}。"
                "请在正文中明确标注内部合成、内部构造或内部测试资料。"
            )

        documents.append(CorpusDocument(
            path=path,
            content=content,
            source_uri=path.resolve().as_uri(),
            sha256=hashlib.sha256(raw).hexdigest(),
            size_bytes=len(raw),
        ))
    return documents


class NexentClient:
    def __init__(self, api_base: str, email: str, password: str, timeout: int) -> None:
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout
        self.opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self._json("/user/signin", {"email": email, "password": password})

    def _json(self, path: str, body: dict | list | None = None) -> dict:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = Request(
            self.api_base + path,
            data=data,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            # Do not echo upstream response bodies, which may contain account data.
            raise SyncError(f"Nexent 请求失败，HTTP {exc.code}，路径 {path}") from None
        except (URLError, TimeoutError, OSError):
            raise SyncError(f"无法连接 Nexent，路径 {path}") from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SyncError(f"Nexent 返回了无法解析的 JSON，路径 {path}") from None
        if not isinstance(result, dict):
            raise SyncError(f"Nexent 返回结构异常，路径 {path}")
        return result

    def files(self, index_id: str) -> list[dict]:
        endpoint = "/indices/" + quote(index_id, safe="") + "/files"
        result = self._json(endpoint)
        files = result.get("files")
        if not isinstance(files, list):
            raise SyncError("Nexent 文件清单响应缺少 files 列表")
        return [row for row in files if isinstance(row, dict)]

    def submit(self, index_id: str, documents: list[CorpusDocument]) -> dict:
        endpoint = "/indices/" + quote(index_id, safe="") + "/documents"
        payload = []
        for document in documents:
            title = document.content.splitlines()[0].strip()[:300]
            payload.append({
                "filename": document.path.name,
                "path_or_url": document.source_uri,
                "source_type": "url",
                "file_size": document.size_bytes,
                "content": document.content,
                "metadata": {
                    "title": title or document.path.stem,
                    "languages": ["zh"],
                    "process_source": "项目内部病理交接流程语料",
                    "validation_scope": "internal_test",
                    "source_sha256": document.sha256,
                },
            })
        return self._json(endpoint, payload)


def _indexed_by_uri(files: list[dict]) -> dict[str, dict]:
    return {
        row["path_or_url"]: row
        for row in files
        if isinstance(row.get("path_or_url"), str)
        and row.get("chunk_count", 0)
        and row.get("status") == "COMPLETED"
    }


def synchronize(
    *, client: NexentClient, index_id: str, corpus: Path, wait_seconds: int,
) -> dict:
    documents = load_corpus(corpus)
    current_files = client.files(index_id)
    completed = _indexed_by_uri(current_files)
    remote_by_uri = {row.get("path_or_url"): row for row in current_files}
    old_manifest_path = corpus / MANIFEST_NAME
    previous_hashes: dict[str, str] = {}
    if old_manifest_path.is_file():
        try:
            old_manifest = json.loads(old_manifest_path.read_text(encoding="utf-8"))
            previous_hashes = {
                item["source_uri"]: item["sha256"]
                for item in old_manifest.get("documents", [])
                if isinstance(item, dict)
                and isinstance(item.get("source_uri"), str)
                and isinstance(item.get("sha256"), str)
            }
        except (OSError, json.JSONDecodeError, AttributeError, TypeError):
            raise SyncError("已有导入清单无法读取，请先检查 nexent-corpus-manifest.json") from None

    stale = []
    unfinished = []
    for document in documents:
        remote = remote_by_uri.get(document.source_uri)
        if not remote:
            continue
        if document.source_uri not in completed:
            unfinished.append({
                "filename": document.path.name,
                "status": remote.get("status", "UNKNOWN"),
                "error": remote.get("error_reason"),
            })
            continue
        prior_hash = previous_hashes.get(document.source_uri)
        if prior_hash and prior_hash != document.sha256:
            stale.append(document.path.name)
        remote_size = remote.get("file_size")
        if isinstance(remote_size, int) and remote_size != document.size_bytes:
            stale.append(document.path.name)
    if stale:
        raise SyncError(
            "语料内容与已索引版本不一致，已停止以免继续检索旧内容："
            + ", ".join(sorted(set(stale)))
            + "。请先在 Nexent 中明确替换对应文档，再重新同步。"
        )
    if unfinished:
        raise SyncError(
            "知识库已有同路径的未完成资料，为避免重复入库已停止："
            + json.dumps(unfinished, ensure_ascii=False)
            + "。先在 Nexent 清理或恢复失败记录，再重新同步。"
        )

    pending = [document for document in documents if document.source_uri not in completed]

    submission = None
    if pending:
        submission = client.submit(index_id, pending)
        if submission.get("success") is not True:
            raise SyncError("Nexent 未确认本批文档导入成功")
        if submission.get("total_indexed") != len(pending):
            raise SyncError(
                f"Nexent 索引数量不一致：提交 {len(pending)} 份，"
                f"响应 {submission.get('total_indexed')} 份"
            )

    deadline = time.monotonic() + max(0, wait_seconds)
    while True:
        latest = client.files(index_id)
        completed = _indexed_by_uri(latest)
        missing = [document for document in documents if document.source_uri not in completed]
        if not missing or time.monotonic() >= deadline:
            break
        time.sleep(min(2, max(0, deadline - time.monotonic())))

    if missing:
        details = []
        by_uri = {row.get("path_or_url"): row for row in latest}
        for document in missing:
            row = by_uri.get(document.source_uri, {})
            details.append({
                "filename": document.path.name,
                "status": row.get("status", "NOT_FOUND"),
                "error": row.get("error_reason"),
            })
        raise SyncError("有资料尚未完成索引：" + json.dumps(details, ensure_ascii=False))

    manifest = {
        "manifest_version": 1,
        "validation_scope": "internal_test",
        "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "index_id": index_id,
        "corpus_directory": str(corpus.resolve()),
        "document_count": len(documents),
        "indexed_count": len(documents),
        "documents": [
            {
                "filename": document.path.name,
                "source_uri": document.source_uri,
                "size_bytes": document.size_bytes,
                "sha256": document.sha256,
                "nexent_status": completed[document.source_uri].get("status"),
                "chunk_count": completed[document.source_uri].get("chunk_count"),
            }
            for document in documents
        ],
    }
    destination = corpus / MANIFEST_NAME
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(destination)
    return {"manifest": manifest, "newly_submitted": len(pending), "submission": submission}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index_id", nargs="?", default=DEFAULT_INDEX_ID,
                        help="Nexent knowledge base index ID")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--api", default=os.getenv("PATHOLOGY_NEXENT_WEB_API", DEFAULT_API))
    parser.add_argument("--email", default=os.getenv("PATHOLOGY_NEXENT_EMAIL"))
    parser.add_argument("--wait-seconds", type=int, default=180)
    parser.add_argument("--request-timeout", type=int, default=240)
    args = parser.parse_args()

    email = args.email or input("Nexent account email: ").strip()
    if not email:
        print("Nexent 邮箱不能为空", file=sys.stderr)
        return 2
    password = getpass.getpass("Nexent password: ")
    if not password:
        print("Nexent 密码不能为空", file=sys.stderr)
        return 2

    try:
        client = NexentClient(args.api, email, password, args.request_timeout)
        result = synchronize(
            client=client,
            index_id=args.index_id,
            corpus=args.corpus,
            wait_seconds=args.wait_seconds,
        )
    except SyncError as exc:
        print(f"同步失败：{exc}", file=sys.stderr)
        return 1

    manifest = result["manifest"]
    print(json.dumps({
        "status": "completed",
        "validation_scope": manifest["validation_scope"],
        "indexed": manifest["indexed_count"],
        "newly_submitted": result["newly_submitted"],
        "manifest": str(args.corpus / MANIFEST_NAME),
        "documents": manifest["documents"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
