import json
import os
import re
import stat
import time
from pathlib import Path
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    load_pem_private_key,
    load_pem_public_key,
)

from .protocol import AUDIENCE, BFF, DECISIONS, ISSUER, POLICY, TENANT, WORKFLOW, digest
from .store import Problem


def protected_config(path, *, root=False):
    path = Path(path)
    directory = path.parent.lstat()
    owner = 0 if root else os.geteuid()
    if (
        not path.is_absolute()
        or not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid not in {0, owner}
        or directory.st_mode & 0o022
    ):
        raise ValueError("Configuration requires a protected directory")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW)) as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in {0, owner}
            or info.st_mode & 0o027
            or (
                info.st_mode & 0o040
                and info.st_gid not in {os.getegid(), *os.getgroups()}
            )
        ):
            raise ValueError("Configuration requires a protected file")
        return json.load(stream)


def actor_id(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value):
        raise ValueError("Invalid configured principal ID")
    return value


def private_key(value):
    key = load_pem_private_key(value.encode(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise TypeError("Expected Ed25519 receipt key")
    return key


def public_key(value):
    key = load_pem_public_key(value.encode())
    if not isinstance(key, Ed25519PublicKey):
        raise TypeError("Expected Ed25519 receipt key")
    return key


def human(token, key, subject, raw, *, path=DECISIONS):
    try:
        if jwt.get_unverified_header(token) != {
            "alg": "HS256",
            "typ": "workday-human-decision+jwt",
        }:
            raise ValueError()
        claims = jwt.decode(
            token,
            key,
            algorithms=["HS256"],
            issuer=BFF,
            audience="workday-approval-service",
            options={"require": ["sub", "exp", "iat", "jti"], "strict_aud": True},
        )
        if (
            type(claims["iat"]) is not int
            or type(claims["exp"]) is not int
            or not 0 < claims["exp"] - claims["iat"] <= 60
            or claims["sub"] != subject
            or claims.get("method") != "POST"
            or claims.get("path") != path
            or claims.get("body_sha256") != digest(raw)
        ):
            raise ValueError()
        return str(UUID(claims["jti"]))
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError):
        raise Problem("invalid_attestation", 403) from None


def receipt_fields(request_id, manifest_hash, selected, subject):
    return {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": subject,
        "tenant": TENANT,
        "workflow": WORKFLOW["id"],
        "workflow_version": WORKFLOW["version"],
        "policy_version": POLICY,
        "revision": 1,
        "request_id": request_id,
        "manifest_sha256": manifest_hash,
        "selected_item_ids": selected,
    }


def sign_receipt(config, key, state, item_id, attempt):
    from datetime import datetime

    decision = state["decision"]
    fields = receipt_fields(
        state["id"],
        state["manifest_sha256"],
        decision["selected_item_ids"],
        decision["by"]["id"],
    )
    fields.update(
        iat=int(time.time()),
        exp=int(datetime.fromisoformat(state["expires_at"]).timestamp()),
        item_id=item_id,
        attempt_id=attempt,
    )
    return jwt.encode(
        fields,
        key,
        algorithm="EdDSA",
        headers={"typ": "gamcp-execution+jwt", "kid": config["kid"]},
    )


def verify_receipt(token, config):
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    if (
        not isinstance(kid, str)
        or kid not in config["trusted_keys"]
        or header != {"kid": kid, "typ": "gamcp-execution+jwt", "alg": "EdDSA"}
    ):
        raise ValueError("Untrusted execution receipt")
    claims = jwt.decode(
        token,
        public_key(config["trusted_keys"][kid]),
        algorithms=["EdDSA"],
        issuer=ISSUER,
        audience=AUDIENCE,
        options={
            "require": [
                "iat",
                "exp",
                "sub",
                "item_id",
                "attempt_id",
                "request_id",
                "manifest_sha256",
                "selected_item_ids",
            ],
            "strict_aud": True,
        },
    )
    expected = receipt_fields(
        claims["request_id"],
        claims["manifest_sha256"],
        claims["selected_item_ids"],
        config["owner_subject"],
    )
    if (
        any(claims.get(k) != v for k, v in expected.items())
        or type(claims["revision"]) is not int
        or type(claims["iat"]) is not int
        or type(claims["exp"]) is not int
        or not 0 < claims["exp"] - claims["iat"] <= 1800
    ):
        raise ValueError("Invalid execution receipt")
    return claims
