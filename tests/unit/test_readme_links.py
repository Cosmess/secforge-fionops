"""O README.md é a página do PyPI: link relativo quebra lá (achado da 0.2.1)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = "https://github.com/Cosmess/secforge-fionops"
LINK = re.compile(r"\]\(([^)\s]+)\)")


def test_readme_links_are_absolute_and_point_to_existing_files() -> None:
    targets = LINK.findall((ROOT / "README.md").read_text(encoding="utf-8"))
    assert targets
    relative = [t for t in targets if not t.startswith(("https://", "http://", "mailto:"))]
    assert relative == []
    for target in targets:
        for kind in ("/blob/main/", "/tree/main/"):
            prefix = BASE + kind
            if target.startswith(prefix):
                path = target.removeprefix(prefix).partition("#")[0]
                assert (ROOT / path).exists(), target
