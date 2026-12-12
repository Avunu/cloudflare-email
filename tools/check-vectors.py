#!/usr/bin/env python3
"""Check the inbound contract's shared test vectors.

1. Each vector in spec/inbound-contract.json is recomputed: HMAC-SHA256(secret, "<timestamp>." + body),
   hex, with the "v1=" prefix.
2. Each project that signs or verifies a delivery must still pin every vector's digest somewhere in
   its tests (the files under the paths listed in PROJECTS). A project whose submodule is not checked
   out fails the check rather than being skipped.

Standard library only. Run from the repository root: python3 tools/check-vectors.py
"""

import hashlib
import hmac
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The projects that implement the contract, and where each one's tests live.
PROJECTS = {
    "cloudflare-email-relay": ["test"],
    "cloudflare_email_delivery": ["cloudflare_email_delivery/tests"],
    "mail-addons": ["mail_cloudflare/tests"],
}


def sign(secret: str, timestamp: str, body: str) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body.encode(), hashlib.sha256)
    return f"v1={digest.hexdigest()}"


def main() -> int:
    spec = json.loads((ROOT / "spec" / "inbound-contract.json").read_text())
    errors = []
    digests = []
    for vector in spec["signature"]:
        got = sign(vector["secret"], vector["timestamp"], vector["body"])
        if got != vector["signature"]:
            errors.append(f"spec: vector {vector['name']!r} recomputes to {got}, not {vector['signature']}")
        digests.append((vector["name"], vector["signature"].removeprefix("v1=")))

    for project, paths in PROJECTS.items():
        base = ROOT / "projects" / project
        if not base.is_dir() or not any(base.iterdir()):
            errors.append(f"{project}: submodule not checked out (git submodule update --init)")
            continue
        texts = []
        for rel in paths:
            for file in sorted((base / rel).rglob("*")):
                if file.is_file() and file.suffix in {".py", ".ts", ".js", ".php", ".json"}:
                    texts.append(file.read_text(errors="replace"))
        joined = "\n".join(texts)
        for name, digest in digests:
            if digest not in joined:
                errors.append(f"{project}: no test under {', '.join(paths)} pins vector {name!r} ({digest[:12]}...)")
            else:
                print(f"ok   {project}: pins vector {name!r}")

    for error in errors:
        print(f"FAIL {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
