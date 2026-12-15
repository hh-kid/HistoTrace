import base64
import hashlib
import json
import os
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

import jwt
from fastapi import HTTPException, Request, status
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import DPoPProof

max_proof_age = timedelta(seconds=120)
max_clock_skew = timedelta(seconds=5)
coordinate_pattern = re.compile(r"[A-Za-z0-9_-]{43}")
required_claims = ["jti", "htm", "htu", "iat"]


def digest_base64(value: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(value).digest()).rstrip(b"=").decode("ascii")


def invalid_proof() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "请提供与会话匹配的有效 DPoP 请求证明",
        headers={"WWW-Authenticate": 'DPoP error="invalid_dpop_proof"'},
    )


def request_target(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname is None or parsed.username is not None:
        raise ValueError("Invalid HTTP URI")
    host = parsed.hostname
    authority = f"[{host}]" if ":" in host else host
    default_port = 443 if parsed.scheme == "https" else 80
    if parsed.port is not None and parsed.port != default_port:
        authority = f"{authority}:{parsed.port}"
    return urlunsplit((parsed.scheme, authority, parsed.path or "/", "", ""))


def accept_proof(
    request: Request,
    db: Session,
    *,
    expected_thumbprint: str | None = None,
    access_token: str | None = None,
) -> str:
    proofs = request.headers.getlist("DPoP")
    if len(proofs) != 1 or len(proofs[0]) > 4096:
        raise invalid_proof()

    proof = proofs[0]
    origin = os.getenv("PATHOLOGY_DPOP_ORIGIN", "http://127.0.0.1:8012")
    target = request_target(origin.rstrip("/") + request.url.path)
    try:
        header = jwt.get_unverified_header(proof)
        key = header.get("jwk")
        if header.get("typ") != "dpop+jwt" or header.get("alg") != "ES256" or "crit" in header:
            raise ValueError("Unsupported proof header")
        if (
            not isinstance(key, dict)
            or set(key) != {"kty", "crv", "x", "y"}
            or key["kty"] != "EC"
            or key["crv"] != "P-256"
        ):
            raise ValueError("Expected a P-256 public key")
        for name in ("x", "y"):
            value = key[name]
            if not isinstance(value, str) or not coordinate_pattern.fullmatch(value):
                raise ValueError("Invalid public key coordinate")
            canonical = base64.urlsafe_b64encode(base64.urlsafe_b64decode(value + "="))
            if canonical.rstrip(b"=").decode("ascii") != value:
                raise ValueError("Non-canonical public key coordinate")
        public_key = jwt.algorithms.ECAlgorithm.from_jwk(key)
        claims = jwt.decode(
            proof, public_key, algorithms=["ES256"],
            options={"require": required_claims, "verify_iat": False},
        )
        if claims["htm"] != request.method or claims["htu"] != target:
            raise ValueError("Proof targets a different endpoint")
        if type(claims["iat"]) is not int:
            raise ValueError("Expected an integer issue time")
        issued_at = datetime.fromtimestamp(claims["iat"], UTC)
        if not isinstance(claims["jti"], str) or not 1 <= len(claims["jti"]) <= 128:
            raise ValueError("Invalid proof identifier")
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError, OSError):
        raise invalid_proof() from None

    now = datetime.now(UTC)
    if issued_at <= now - max_proof_age or issued_at > now + max_clock_skew:
        raise invalid_proof()
    expires_at = issued_at + max_proof_age
    thumbprint = digest_base64(json.dumps(key, sort_keys=True, separators=(",", ":")).encode())
    if expected_thumbprint is not None and thumbprint != expected_thumbprint:
        raise invalid_proof()
    if access_token is not None and claims.get("ath") != digest_base64(access_token.encode("ascii")):
        raise invalid_proof()

    proof_digest = hashlib.sha256(
        json.dumps([thumbprint, claims["jti"]], separators=(",", ":")).encode()
    ).hexdigest()
    inserted = db.scalar(
        insert(DPoPProof)
        .values(proof_digest=proof_digest, expires_at=expires_at)
        .on_conflict_do_nothing(index_elements=[DPoPProof.proof_digest])
        .returning(DPoPProof.proof_digest)
    )
    if inserted is None:
        raise invalid_proof()
    return thumbprint
