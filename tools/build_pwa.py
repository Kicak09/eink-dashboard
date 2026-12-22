#!/usr/bin/env python3
"""Refresh the iPad app in docs/ after editing data/ or docs/.

Copies the flashcards, quotes and offline readings, then stamps sw.js with a
content hash so installed iPads download the new version.
"""
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from liturgy import OFFLINE_GOSPELS, OFFLINE_PSALMS  # noqa: E402

for name in ("fiszki.json", "ksiazka_cytaty.json"):
    shutil.copyfile(ROOT / "data" / name, DOCS / "data" / name)
(DOCS / "data" / "czytania.json").write_text(
    json.dumps({"gospels": OFFLINE_GOSPELS, "psalms": OFFLINE_PSALMS}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
)

sw = DOCS / "sw.js"
source = re.sub(r'const CACHE = "[^"]*"', 'const CACHE = "fiszki-dev"', sw.read_text(encoding="utf-8"))
digest = hashlib.sha256(source.encode())
for path in sorted(p for p in DOCS.rglob("*") if p.is_file() and p != sw):
    digest.update(path.relative_to(DOCS).as_posix().encode() + path.read_bytes())
version = digest.hexdigest()[:12]
sw.write_text(source.replace("fiszki-dev", f"fiszki-{version}"), encoding="utf-8")
print("docs/ version", version)
