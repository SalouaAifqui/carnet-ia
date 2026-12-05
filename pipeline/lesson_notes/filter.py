"""Step 3 (free, no LLM): keep one image per slide.

Rules, in this order (thresholds in config):
1. face camera: a large face and little text → a "speaker" segment, no image kept;
2. slides that build up step by step: when an image is contained in the next one, keep only the
   more complete one. "Contained": all its words (OCR) are still in the next image, with more
   words, or all its pixels are still there, with more. A slide whose example is replaced by
   another one is not contained: its words are replaced, not completed;
3. duplicates: two consecutive images that look the same (perceptual hash) → keep one.
A dropped image never drops time: its segment is merged into the image that is kept, so the
instructor's words of that moment stay attached to it (step 5).
"""
from __future__ import annotations

import html
import json
import re
import shutil
from pathlib import Path

import cv2
import imagehash
import numpy as np
import pytesseract
from PIL import Image

from .frames import mmss

FACES = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")


def gray(path: Path, width: int = 480) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    height = int(image.shape[0] * width / image.shape[1])
    return cv2.GaussianBlur(cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA), (3, 3), 0)


def ink(image: np.ndarray, background_gap: int) -> np.ndarray:
    """Everything that is not the page background (text, drawings, coloured panels)."""
    background = int(np.bincount(image.ravel()).argmax())
    return np.abs(image.astype(int) - background) > background_gap


def contained(a: np.ndarray, b: np.ndarray, config: dict) -> bool:
    """True when image b shows everything image a shows, plus something more."""
    if a.shape != b.shape:
        return False
    ink_a, ink_b = ink(a, config["ink_gap"]), ink(b, config["ink_gap"])
    if ink_a.sum() == 0:                       # a blank page is contained in anything that follows
        return ink_b.sum() > 0
    same = np.abs(a.astype(int) - b.astype(int)) < config["same_pixel"]
    kept = (same & ink_a).sum() / ink_a.sum()
    return kept >= config["build_kept"] and ink_b.sum() > ink_a.sum() * 1.02


def face_share(path: Path) -> float:
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    scale = 960 / image.shape[1]
    small = cv2.resize(image, (960, int(image.shape[0] * scale)))
    faces = FACES.detectMultiScale(small, scaleFactor=1.1, minNeighbors=6, minSize=(40, 40))
    if len(faces) == 0:
        return 0.0
    return max(w * h for _, _, w, h in faces) / (small.shape[0] * small.shape[1])


def words(path: Path) -> list[str]:
    """The words of an image, as Tesseract reads them (lower case, one letter words dropped)."""
    text = pytesseract.image_to_string(Image.open(path)).lower()
    return [w for w in re.findall(r"[a-z0-9][a-z0-9.,%$€'-]*[a-z0-9%]|[a-z0-9]{2,}", text) if len(w) > 1]


def words_contained(a: list[str], b: list[str], share: float) -> bool:
    """All (or nearly all, OCR is imperfect) of a's words are in b, and b has more."""
    if len(b) <= len(a):
        return False
    if len(a) <= 3:                            # an almost empty image (a logo, a bare title)
        return True
    in_b = set(b)
    return sum(w in in_b for w in a) / len(a) >= share


def filter_frames(folder: Path, config: dict) -> dict:
    frames = json.loads((folder / "frames" / "frames.json").read_text())
    for i, f in enumerate(frames, 1):
        f["n"] = i
    items, removed = [], []

    # 1. the instructor on camera
    for f in frames:
        path = folder / "frames" / f["file"]
        share = face_share(path)
        f["words"] = words(path)
        if share >= config["face_min_share"] and len(f["words"]) <= config["face_max_words"]:
            removed.append({**f, "reason": f"instructor on camera (face {share:.1%} of the image)"})
            items.append({**f, "kind": "speaker"})
        else:
            items.append({**f, "kind": "slide"})

    # 2. builds and 3. duplicates, between consecutive slides
    slides = [x for x in items if x["kind"] == "slide"]
    images = {x["n"]: gray(folder / "frames" / x["file"]) for x in slides}
    hashes = {x["n"]: imagehash.phash(Image.open(folder / "frames" / x["file"])) for x in slides}
    i = 0
    while i < len(items) - 1:
        a, b = items[i], items[i + 1]
        if a["kind"] == b["kind"] == "slide":
            reason = None
            if words_contained(a["words"], b["words"], config["words_kept"]) or \
                    contained(images[a["n"]], images[b["n"]], config):
                reason = f"incomplete: the same slide is complete in image #{b['n']}"
            elif hashes[a["n"]] - hashes[b["n"]] < config["phash_distance"]:
                reason = f"duplicate of image #{b['n']}"
            if reason:
                removed.append({**a, "reason": reason})
                b["start"] = a["start"]                    # its time goes to the image that is kept
                b.setdefault("merged", []).insert(0, a["n"])
                b["merged"][0:0] = a.get("merged", [])
                items.pop(i)
                i = max(i - 1, 0)                          # the kept one may itself be part of a build
                continue
        i += 1

    out = folder / "slides"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    kept = []
    for k, x in enumerate(items, 1):
        entry = {"index": k, "kind": x["kind"], "start": x["start"], "end": x["end"],
                 "from_frames": sorted(x.get("merged", []) + [x["n"]])}
        if x["kind"] == "slide":
            entry["words"] = len(x["words"])
            name = f"slide_{k:03d}.png"
            shutil.copy(folder / "frames" / x["file"], out / name)
            entry["image"] = name
        kept.append(entry)
    removed = [{k: v for k, v in r.items() if k != "words"} for r in removed]
    (out / "slides.json").write_text(json.dumps({"segments": kept, "removed": removed}, indent=2))
    write_review(folder, kept, removed)
    return {"frames": len(frames), "slides": sum(x["kind"] == "slide" for x in kept),
            "speaker_segments": sum(x["kind"] == "speaker" for x in kept), "removed": len(removed)}


def write_review(folder: Path, kept: list, removed: list) -> None:
    """slides/index.html: the slides kept, then every image removed with its reason."""
    def card(src, caption, faded=False):
        return (f'<figure{" class=gone" if faded else ""}><a href="{src}"><img src="{src}" loading="lazy"></a>'
                f"<figcaption>{caption}</figcaption></figure>")
    rows = []
    for x in kept:
        span = f"{mmss(x['start'])}–{mmss(x['end'])}"
        merged = f" · images #{', #'.join(map(str, x['from_frames']))}" if len(x["from_frames"]) > 1 else ""
        if x["kind"] == "slide":
            rows.append(card(x["image"], f"<b>Slide {x['index']}</b> · {span}{merged}"))
        else:
            rows.append(f'<figure class="speaker"><div>🎤 instructor on camera</div>'
                        f"<figcaption><b>Segment {x['index']}</b> · {span} (words kept, no image)</figcaption></figure>")
    gone = [card(f"../frames/{r['file']}", f"image #{r['n']} · {mmss(r['start'])}–{mmss(r['end'])}<br>"
                 f"{html.escape(r['reason'])}", faded=True) for r in removed]
    page = f"""<!doctype html><meta charset="utf-8"><title>Slides</title>
<style>body{{font:14px system-ui;margin:24px;background:#f6f7f9}}
main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:14px;margin-bottom:32px}}
figure{{margin:0;background:#fff;border:1px solid #ddd;border-radius:8px;overflow:hidden}}
img{{width:100%;display:block}} figcaption{{padding:6px 10px;color:#444}}
.gone img{{opacity:.55}} .speaker div{{height:150px;display:grid;place-items:center;background:#eef;font-size:18px}}</style>
<h1>{sum(x['kind'] == 'slide' for x in kept)} slides kept</h1><main>{''.join(rows)}</main>
<h1>{len(removed)} images removed</h1><main>{''.join(gone)}</main>"""
    (folder / "slides" / "index.html").write_text(page)
