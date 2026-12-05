"""Step 4: what the site has. Sections come from taxonomy.yaml (a closed list, Saloua 2026-11-29).

blank: true in sources.yaml → the existing pages are ignored (test on an empty site, decision D8):
the plan and the articles do not take what was written before into account.
"""
from __future__ import annotations

from pathlib import Path

import yaml


def sections(taxonomy: dict) -> list[dict]:
    """Every section and subsection, flattened, with its full path (Track › Section › Subsection)."""
    out = []
    for track in taxonomy["tracks"]:
        def walk(items, path):
            for s in items:
                here = path + [s["title"]]
                out.append({"id": s["id"], "path": " › ".join(here), "folder": s["folder"], "scope": s.get("scope", ""),
                            "track": track["title"]})
                walk(s.get("subsections", []), here)
        walk(track["sections"], [track["title"]])
    return out


def build_index(site_config: dict, base: Path) -> dict:
    taxonomy = yaml.safe_load((base / site_config["taxonomy"]).read_text())
    if not site_config.get("blank"):
        raise NotImplementedError("Indexing existing pages comes in phase C (ROUTE_CONCEPT, embeddings).")
    return {"sections": sections(taxonomy), "pages": []}
