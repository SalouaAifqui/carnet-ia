"""LLM judges: they list issues, they never rewrite. Code checks every quote they give.

Rules (BRIEF.md, « LLM juges »):
- an issue must quote its evidence; the quote is checked against the real text (rapidfuzz >= 90):
  missing / misreading → the SOURCE quote must exist; invented / unattributed / code → the OUTPUT
  quote must exist.
  An issue whose evidence cannot be found is discarded;
- only "critical" issues trigger the one allowed correction; "minor" ones are only reported.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytesseract
from PIL import Image
from rapidfuzz import fuzz

MATCH = 90


def normalise(text: str) -> str:
    text = re.sub(r"\[S\d+[^\]]*\]", " ", text or "")
    text = re.sub(r"[*_`#>|\"'“”‘’()\[\]]", " ", text.lower())
    return " ".join(text.split())


def found(quote: str | None, corpus: str) -> bool:
    quote = normalise(quote or "")
    if len(quote) < 8:
        return False
    return quote in corpus or fuzz.partial_ratio(quote, corpus) >= MATCH


def ocr_text(folder: Path) -> str:
    """The words on the source's images (slides, figures), read once and kept in pipeline/ocr.json:
    judges may quote what a slide shows, not only what is said."""
    cache = folder / "pipeline" / "ocr.txt"
    if cache.exists():
        return cache.read_text()
    data = json.loads((folder / "source.json").read_text())
    texts = [pytesseract.image_to_string(Image.open(folder / image))
             for s in data["segments"] for image in s["images"]]
    cache.parent.mkdir(exist_ok=True)
    cache.write_text("\n".join(texts))
    return cache.read_text()


def parse_json(text: str):
    """The JSON in a model's answer (with or without ``` fences)."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise ValueError("no JSON in the answer")
    end = max(text.rfind("}"), text.rfind("]"))
    return json.loads(text[start:end + 1])


def verify(issues: list[dict], source_corpus: str, output_corpus: str) -> tuple[list[dict], list[dict]]:
    """(kept, discarded): an issue is kept only if its evidence is really there."""
    kept, discarded = [], []
    for issue in issues:
        kind = issue.get("type")
        if kind in ("invented", "code", "unattributed"):
            ok = found(issue.get("output_quote"), output_corpus)
        else:
            ok = found(issue.get("source_quote"), source_corpus)
        (kept if ok else discarded).append(issue)
    return kept, discarded


def critical(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("severity") == "critical"]


def issues_block(issues: list[dict]) -> str:
    return "\n".join(f"{n}. [{i.get('type')}] {i.get('explanation')}\n   source: {i.get('source_quote')}\n"
                     f"   output: {i.get('output_quote')}" for n, i in enumerate(issues, 1))
