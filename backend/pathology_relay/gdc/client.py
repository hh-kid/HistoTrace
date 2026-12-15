"""Minimal GDC REST client. Uses only the public API."""

from __future__ import annotations

import hashlib
import json
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

API_ROOT = "https://api.gdc.cancer.gov"
DOWNLOAD_ROOT = "https://api.gdc.cancer.gov/data"
OPEN_ACCESS = "open"


class GDCError(RuntimeError):
    pass


class GDCClient:
    def __init__(self, api_root: str = API_ROOT, timeout: int = 180, retries: int = 3) -> None:
        self.api_root = api_root.rstrip("/")
        self.timeout = timeout
        self.retries = retries

    def post_json(self, endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
        url = self.api_root + endpoint
        payload = json.dumps(body).encode("utf-8")
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            request = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "huaweict-pathology-phase1/0.1",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read()
                data = json.loads(raw)
                warnings = data.get("warnings") or {}
                if warnings:
                    logger.warning("GDC warnings for %s: %s", endpoint, json.dumps(warnings)[:2000])
                return data
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_error = exc
                logger.warning("GDC POST %s attempt %s failed: %s", endpoint, attempt, exc)
                time.sleep(min(2 * attempt, 8))
        raise GDCError(f"GDC request failed: {endpoint}: {last_error}")

    def download(self, file_id: str, dest: Path, expected_md5: str | None, expected_size: int | None) -> dict[str, Any]:
        """Download one open file. Skip when the existing file already matches MD5."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        url = f"{DOWNLOAD_ROOT}/{file_id}"
        if dest.exists() and expected_md5:
            local_md5 = md5_file(dest)
            if local_md5 == expected_md5.lower():
                logger.info("skip existing %s md5 ok", dest.name)
                return {
                    "download_url": url,
                    "local_path": str(dest),
                    "bytes": dest.stat().st_size,
                    "md5sum_local": local_md5,
                    "md5_match": True,
                    "skipped_existing": True,
                    "error": None,
                }
        temp = dest.with_suffix(dest.suffix + ".part")
        request = urllib.request.Request(url, headers={"User-Agent": "huaweict-pathology-phase1/0.1"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                digest = hashlib.md5()
                size = 0
                with temp.open("wb") as handle:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        handle.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if temp.exists():
                temp.unlink()
            logger.error("download failed %s: %s", file_id, exc)
            return {
                "download_url": url,
                "local_path": str(dest),
                "bytes": 0,
                "md5sum_local": None,
                "md5_match": False,
                "skipped_existing": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        local_md5 = digest.hexdigest()
        md5_match = expected_md5 is None or local_md5 == expected_md5.lower()
        size_match = expected_size is None or size == expected_size
        if not md5_match or not size_match:
            logger.error(
                "checksum mismatch %s md5 %s expected %s size %s expected %s",
                file_id,
                local_md5,
                expected_md5,
                size,
                expected_size,
            )
            return {
                "download_url": url,
                "local_path": str(temp),
                "bytes": size,
                "md5sum_local": local_md5,
                "md5_match": False,
                "skipped_existing": False,
                "error": "md5_or_size_mismatch",
            }
        temp.replace(dest)
        return {
            "download_url": url,
            "local_path": str(dest),
            "bytes": size,
            "md5sum_local": local_md5,
            "md5_match": True,
            "skipped_existing": False,
            "error": None,
        }


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
