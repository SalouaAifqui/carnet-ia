"""Step 3 (free, no LLM): keep one image per slide.

Keep by default; remove an image only on proof from its pixels. Rules, in this order (thresholds in config):
1. face camera: a large face and little text → a "speaker" segment, no image kept;
2. slides that build up step by step: image a is removed when image b, the image that came right
   after it in the video, shows every pixel of a's content, plus more. Content is measured against
   the video's own background (the median of its images, from `background_min_frames` images on),
   so a dark textured background is not mistaken for content;
3. duplicates: two consecutive images that look the same (perceptual hash) → keep one.

Words (OCR) never decide: Tesseract reads almost nothing on dark slides, and a card reused from one
screen to the next made two different screens look like a build. They are only counted.
Only pairs of consecutive ORIGINAL images are compared: a kept image is never compared again
with the one before it, so removals cannot cascade (7 screens once ended up merged into one).
A removed image never drops time: its segment is merged into the image that is kept, so the
instructor's words of that moment stay attached to it (step 4). A slide merged from several
images that covers more than `merge_alert_s` seconds raises an alert in slides.json.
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
from PIL import Image, ImageOps

from .frames import mmss

FACES = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")


def gray(path: Path, width: int = 480) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    height = int(image.shape[0] * width / image.shape[1])
    return cv2.GaussianBlur(cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA), (3, 3), 0)


def background(images: list[np.ndarray], min_frames: int) -> np.ndarray | None:
    """The video's own background: the median of its images, pixel by pixel. Content moves from one
    slide to the next, the background does not. None when there are too few images to trust it."""
    same = [i for i in images if i.shape == images[0].shape] if images else []
    if len(same) < min_frames or len(same) != len(images):
        return None
    return np.median(np.stack(same), axis=0).astype(np.uint8)


def ink(image: np.ndarray, gap: int, page: np.ndarray | None = None) -> np.ndarray:
    """Everything that is not the background (text, drawings, coloured panels). The background is the
    video's median image when there is one, else the most common grey level of this image."""
    if page is None:
        page = np.full_like(image, int(np.bincount(image.ravel()).argmax()))
    return np.abs(image.astype(int) - page.astype(int)) > gap


def contained(a: np.ndarray, b: np.ndarray, config: dict, page: np.ndarray | None = None) -> bool:
    """True when image b shows everything image a shows, plus something more (a build step)."""
    if a.shape != b.shape:
        return False
    ink_a, ink_b = ink(a, config["ink_gap"], page), ink(b, config["ink_gap"], page)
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


def ocr_ready(image: Image.Image, dark_below: int = 110) -> Image.Image:
    """Tesseract wants dark text on a light page: dark slides are inverted, and all are enlarged ×2."""
    grey = ImageOps.grayscale(image)
    if np.asarray(grey).mean() < dark_below:
        grey = ImageOps.invert(grey)
    return grey.resize((grey.width * 2, grey.height * 2), Image.LANCZOS)


def words(path: Path) -> list[str]:
    """The words of an image, as Tesseract reads them (lower case, one letter words dropped).
    Counted for the review page, never used to remove an image."""
    text = pytesseract.image_to_string(ocr_ready(Image.open(path))).lower()
    return [w for w in re.findall(r"[a-z0-9][a-z0-9.,%$€'-]*[a-z0-9%]|[a-z0-9]{2,}", text) if len(w) > 1]


def decide(pairs: list[tuple[dict, dict]], images: dict, hashes: dict, config: dict, page) -> dict[int, str]:
    """For each slide n that goes, why. A slide is compared with the ORIGINAL next slide only."""
    reasons = {}
    for a, b in pairs:
        if contained(images[a["n"]], images[b["n"]], config, page):
            reasons[a["n"]] = f"incomplete: the next image #{b['n']} shows all of it, plus more"
        elif hashes[a["n"]] - hashes[b["n"]] < config["phash_distance"]:
            reasons[a["n"]] = f"duplicate of image #{b['n']}"
    return reasons


def merge(items: list[dict], reasons: dict[int, str]) -> tuple[list[dict], list[dict]]:
    """Removed slides give their time to the next item, which is always a slide (pairs never cross a
    speaker segment): a build chain 1 ⊂ 2 ⊂ 3 ends on image 3, which covers the time of all three."""
    kept, removed, pending = [], [], []
    for x in items:
        if x["kind"] == "slide" and x["n"] in reasons:
            removed.append({**x, "reason": reasons[x["n"]]})
            pending.append(x["n"])
            continue
        if pending:
            x = {**x, "start": next(i for i in items if i["n"] == pending[0])["start"], "merged": pending}
            pending = []
        kept.append(x)
    return kept, removed


def filter_frames(folder: Path, config: dict) -> dict:
    frames = json.loads((folder / "frames" / "frames.json").read_text())
    for i, f in enumerate(frames, 1):
        f["n"] = i
    items, removed_faces = [], []

    # 1. the instructor on camera
    for f in frames:
        path = folder / "frames" / f["file"]
        share = face_share(path)
        f["words"] = words(path)
        if share >= config["face_min_share"] and len(f["words"]) <= config["face_max_words"]:
            removed_faces.append({**f, "reason": f"instructor on camera (face {share:.1%} of the image)"})
            items.append({**f, "kind": "speaker"})
        else:
            items.append({**f, "kind": "slide"})

    # 2. builds and 3. duplicates, between consecutive original slides, measured on pixels only
    slides = [x for x in items if x["kind"] == "slide"]
    images = {x["n"]: gray(folder / "frames" / x["file"]) for x in slides}
    hashes = {x["n"]: imagehash.phash(Image.open(folder / "frames" / x["file"])) for x in slides}
    page = background(list(images.values()), config["background_min_frames"])
    pairs = [(a, b) for a, b in zip(items, items[1:]) if a["kind"] == b["kind"] == "slide"]
    reasons = decide(pairs, images, hashes, config, page)
    kept_items, removed = merge(items, reasons)
    removed = removed_faces + removed

    out = folder / "slides"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    kept, alerts = [], []
    for k, x in enumerate(kept_items, 1):
        entry = {"index": k, "kind": x["kind"], "start": x["start"], "end": x["end"],
                 "from_frames": sorted(x.get("merged", []) + [x["n"]])}
        if x["kind"] == "slide":
            entry["words"] = len(x["words"])
            name = f"slide_{k:03d}.png"
            shutil.copy(folder / "frames" / x["file"], out / name)
            entry["image"] = name
            span = x["end"] - x["start"]
            if len(entry["from_frames"]) > 1 and span > config["merge_alert_s"]:
                alerts.append(f"slide {k} merges images #{', #'.join(map(str, entry['from_frames']))} "
                              f"and covers {span:.0f} s: check that no screen was lost")
        kept.append(entry)
    removed = [{k: v for k, v in r.items() if k != "words"} for r in removed]
    (out / "slides.json").write_text(json.dumps({"segments": kept, "removed": removed, "alerts": alerts,
                                                 "background": "video median" if page is not None
                                                 else "per image"}, indent=2))
    write_review(folder, kept, removed, alerts)
    return {"frames": len(frames), "slides": sum(x["kind"] == "slide" for x in kept),
            "speaker_segments": sum(x["kind"] == "speaker" for x in kept),
            "removed": len(removed) - len(removed_faces), "alerts": alerts}


def write_review(folder: Path, kept: list, removed: list, alerts: list | None = None) -> None:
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
.gone img{{opacity:.55}} .alert{{background:#fff3cd;padding:8px 12px;border-radius:6px}} .speaker div{{height:150px;display:grid;place-items:center;background:#eef;font-size:18px}}</style>
{"".join(f"<p class=alert>⚠ {html.escape(a)}</p>" for a in alerts or [])}
<h1>{sum(x['kind'] == 'slide' for x in kept)} slides kept</h1><main>{''.join(rows)}</main>
<h1>{len(removed)} images removed</h1><main>{''.join(gone)}</main>"""
    (folder / "slides" / "index.html").write_text(page)
