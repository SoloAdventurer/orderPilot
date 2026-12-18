"""Policy corpus integrity: only policy files listed in data/policies/manifest.json with a matching
hash are indexed (when guards are on). A planted or edited policy file is skipped and logged.

Regenerate after a reviewed policy change:  python -m app.security.policy_manifest
The command refuses files whose text looks like instructions to the assistant.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
from functools import lru_cache
from pathlib import Path

from app.security.guards import screen_passage

log = logging.getLogger(__name__)

POLICY_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
MANIFEST = POLICY_DIR / "manifest.json"


def file_hash(path: Path) -> str:
    # Normalise line endings so a Windows checkout (CRLF) and the Linux image (LF) agree.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _key(path: Path) -> str:
    return path.relative_to(POLICY_DIR).as_posix()


@lru_cache
def approved_hashes() -> dict[str, str]:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    except FileNotFoundError:
        log.error("policy manifest missing: no policy file is approved")
        return {}


def is_approved(path: Path) -> bool:
    try:
        key = _key(path)
    except ValueError:  # outside the policy directory (tests, ad-hoc corpora)
        return True
    ok = approved_hashes().get(key) == file_hash(path)
    if not ok:
        log.warning("policy file %s is not in the manifest or was modified; not indexed", key)
    return ok


def main() -> None:
    files = sorted(POLICY_DIR.glob("*.md")) + sorted((POLICY_DIR / "archive").glob("*.md"))
    bad = {_key(p): flags for p in files if (flags := screen_passage(p.read_text(encoding="utf-8")))}
    if bad:
        sys.exit(f"refusing to approve policy files with instruction-like text: {bad}")
    MANIFEST.write_text(json.dumps({"files": {_key(p): file_hash(p) for p in files}}, indent=2) + "\n",
                        encoding="utf-8")
    print(f"approved {len(files)} policy files -> {MANIFEST}")


if __name__ == "__main__":
    main()
