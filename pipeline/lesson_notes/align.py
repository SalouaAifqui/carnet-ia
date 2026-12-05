"""Step 4 (free): attach to each slide what the instructor says while it is on screen.

A subtitle line goes to the segment where its middle falls. Writes segments.json and
segments.html (each image with its text, to check the alignment by eye).
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from .frames import mmss

CUE = re.compile(r"(\d+):(\d+):([\d.]+) --> (\d+):(\d+):([\d.]+)[^\n]*\n(.+?)(?:\n\n|\Z)", re.S)


def parse_vtt(text: str) -> list[dict]:
    """Subtitle lines with their start and end in seconds; repeated lines are dropped."""
    cues = []
    for m in CUE.finditer(text):
        h1, m1, s1, h2, m2, s2, words = m.groups()
        lines = words.splitlines()
        timed = [l for l in lines if re.search(r"<\d\d:\d\d", l)]
        if timed:                             # YouTube automatic captions: only the timed line is new
            lines = timed
        elif len(lines) > 1 and cues and lines[0].strip() and lines[0].strip() in cues[-1]["text"]:
            lines = lines[1:]                 # …and their cues repeat the previous line first
        line = re.sub(r"<[^>]+>", "", " ".join(" ".join(lines).split()))
        if not line or (cues and cues[-1]["text"] == line):
            continue
        cues.append({"start": int(h1) * 3600 + int(m1) * 60 + float(s1),
                     "end": int(h2) * 3600 + int(m2) * 60 + float(s2), "text": line})
    return cues


def align(segments: list[dict], cues: list[dict]) -> list[dict]:
    """Each segment gets the subtitle lines whose middle falls inside it (the last one takes the rest)."""
    out = [{**s, "transcript": []} for s in segments]
    for cue in cues:
        middle = (cue["start"] + cue["end"]) / 2
        target = next((s for s in out if s["start"] <= middle < s["end"]), out[-1])
        target["transcript"].append(cue["text"])
    for s in out:
        s["transcript"] = " ".join(s["transcript"])
    return out


def align_lesson(folder: Path) -> dict:
    slides = json.loads((folder / "slides" / "slides.json").read_text())["segments"]
    cues = parse_vtt((folder / "lesson.en.vtt").read_text())
    segments = [{"index": s["index"], "kind": s["kind"], "start": s["start"], "end": s["end"],
                 "image": f"slides/{s['image']}" if s.get("image") else None} for s in slides]
    segments = align(segments, cues)
    (folder / "segments.json").write_text(json.dumps(segments, indent=2, ensure_ascii=False))
    write_review(folder, segments)
    return {"segments": len(segments), "images": sum(bool(s["image"]) for s in segments),
            "words": sum(len(s["transcript"].split()) for s in segments)}


def write_review(folder: Path, segments: list[dict]) -> None:
    cards = []
    for s in segments:
        left = f'<img src="{s["image"]}" loading="lazy">' if s["image"] else '<div class="cam">🎤 on camera</div>'
        cards.append(f'<section>{left}<div><p><b>S{s["index"]}</b> · {mmss(s["start"])}–{mmss(s["end"])}</p>'
                     f'<p>{html.escape(s["transcript"]) or "<i>(nothing said)</i>"}</p></div></section>')
    page = f"""<!doctype html><meta charset="utf-8"><title>Segments</title>
<style>body{{font:14px system-ui;margin:24px;background:#f6f7f9}}
section{{display:grid;grid-template-columns:420px 1fr;gap:16px;background:#fff;border:1px solid #ddd;
border-radius:8px;padding:12px;margin-bottom:12px}} img{{width:100%}} p{{line-height:1.5}}
.cam{{height:120px;display:grid;place-items:center;background:#eef;font-size:18px}}</style>
<h1>Step 4 · each image with what is said while it is shown</h1>{''.join(cards)}"""
    (folder / "segments.html").write_text(page)
