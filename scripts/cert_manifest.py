#!/usr/bin/env python3
"""Build a JSON manifest for the locally generated old/new self-signed certificates."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path


def openssl_text(*args: str) -> str:
    return subprocess.check_output(["openssl", *args], text=True)


def certificate_info(cert_path: Path) -> dict[str, str]:
    text = openssl_text("x509", "-in", str(cert_path), "-noout", "-subject", "-issuer", "-serial")
    fields: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip()
    der = subprocess.check_output(
        ["openssl", "x509", "-in", str(cert_path), "-outform", "DER"]
    )
    fingerprint = hashlib.sha256(der).hexdigest()
    return {
        "cert_path": str(cert_path.resolve()),
        "key_path": str(cert_path.with_suffix(".key").resolve()),
        "subject": fields.get("subject", ""),
        "issuer": fields.get("issuer", ""),
        "serial": fields.get("serial", ""),
        "fingerprint_sha256": fingerprint,
    }


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} CERT_DIR", file=sys.stderr)
        return 2
    cert_dir = Path(sys.argv[1]).resolve()
    manifest = {
        "schema": "ice-workshop-cert-manifest-v1",
        "materials": {
            "old": certificate_info(cert_dir / "old.crt"),
            "new": certificate_info(cert_dir / "new.crt"),
        },
    }
    output = cert_dir / "cert-manifest.json"
    output.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"certificate manifest written: {output}")
    print(f"old fingerprint: {manifest['materials']['old']['fingerprint_sha256']}")
    print(f"new fingerprint: {manifest['materials']['new']['fingerprint_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
