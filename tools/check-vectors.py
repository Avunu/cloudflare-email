#!/usr/bin/env python3
"""Check the shared test vectors of the inbound and outbound contracts.

1. Each vector is recomputed, as hex HMAC-SHA256 with the "v1=" prefix, over
   "<timestamp>." + body (spec/inbound-contract.json) or
   "send.<timestamp>.<id>." + body (spec/outbound-contract.json).
2. Each project that signs or verifies a request must still pin the digest of every vector of its
   contracts somewhere in its tests (the files under the paths listed in PROJECTS). A project whose
   submodule is not checked out fails the check rather than being skipped.

Standard library only. Run from the repository root: python3 tools/check-vectors.py
"""

import hashlib
import hmac
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# What each contract signs in front of the body.
PREFIXES = {
    "inbound-contract.json": "{timestamp}.",
    "outbound-contract.json": "send.{timestamp}.{id}.",
}

# The projects that implement a contract: where each one's tests live, and which contracts.
BOTH = tuple(PREFIXES)
PROJECTS = {
    "email-relay-worker": (["test"], BOTH),
    "cloudflare_email_delivery": (["cloudflare_email_delivery/tests"], BOTH),
    "mail-addons": (["mail_cloudflare/tests"], BOTH),
    "wordpress-cloudflare-email": (["tests/playground"], ("outbound-contract.json",)),
}


def sign(prefix: str, vector: dict[str, str]) -> str:
    payload = prefix.format_map(vector) + vector["body"]
    digest = hmac.new(vector["secret"].encode(), payload.encode(), hashlib.sha256)
    return f"v1={digest.hexdigest()}"


def main() -> int:
    errors = []
    digests = []
    for file_name, prefix in PREFIXES.items():
        spec = json.loads((ROOT / "spec" / file_name).read_text())
        for vector in spec["signature"]:
            got = sign(prefix, vector)
            if got != vector["signature"]:
                errors.append(f"{file_name}: vector {vector['name']!r} recomputes to {got}, not {vector['signature']}")
            digests.append((file_name, vector["name"], vector["signature"].removeprefix("v1=")))

    for project, (paths, contracts) in PROJECTS.items():
        base = ROOT / "projects" / project
        if not base.is_dir() or not any(base.iterdir()):
            errors.append(f"{project}: submodule not checked out (git submodule update --init)")
            continue
        texts = []
        for rel in paths:
            for file in sorted((base / rel).rglob("*")):
                if file.is_file() and file.suffix in {".py", ".ts", ".js", ".mjs", ".php", ".json"}:
                    texts.append(file.read_text(errors="replace"))
        joined = "\n".join(texts)
        for file_name, name, digest in digests:
            if file_name not in contracts:
                continue
            if digest not in joined:
                errors.append(f"{project}: no test under {', '.join(paths)} pins vector {name!r} ({digest[:12]}...)")
            else:
                print(f"ok   {project}: pins vector {name!r}")

    for error in errors:
        print(f"FAIL {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
