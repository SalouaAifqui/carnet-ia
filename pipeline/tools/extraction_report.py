"""Extraction test: does steps 1-4 lose anything? One report per source, a summary table for all.

    python -m tools.extraction_report <url> [<url> …] [--cleanup]

For each URL: the pipeline's own adapter runs (download, images, strict filter, narration), then this
tool checks the result INDEPENDENTLY of the filter, and writes output/extraction-tests/:
    summary.html                 one line per source: green / orange / red, and why
    <name>/report.html           only what needs a human eye: suspect images next to the slide that
                                 should contain them, words of narration left out, filter alerts
With --cleanup, lesson.mp4 and frames/ are deleted once the report is written (slides/ stays):
the report keeps its own small copies of the images it shows.

Checks (no LLM, the same input gives the same report):
1. narration: every word of the subtitles is attached to a segment (100 % expected);
2. screens: one image every `sample_s` seconds over the whole video; each must be shown by the
   slide kept for that moment (its content, measured against the video's median background, is
   at least `covered` inside that slide). Not counted: a face on camera, and a missing part smaller
   than `min_lost_area` of the picture (a cursor). Background = pixels that never change (a log that
   grows stays content). Consecutive suspect samples make one incident;
3. text of removed images: the words read on a removed image are found on the slide that took its
   time (`lost_words` words or more missing = an alert);
4. the strict filter's own alerts (a merged slide covering more than 60 s).
"""
from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

from lesson_notes import config as cfg
from lesson_notes.adapters import ADAPTERS, detect_type
from lesson_notes.align import parse_vtt
from lesson_notes.filter import FACES, background, gray, ink, words
from lesson_notes.frames import mmss

SETTINGS = {"min_samples": 1, "sample_s": 2.0, "covered": 0.7, "lost_words": 4, "orange_max_incidents": 2,
            "min_lost_area": 0.004}
OUT = cfg.ROOT / cfg.load()["output_dir"] / "extraction-tests"


# ---------------------------------------------------------------- checks

def narration_check(folder: Path) -> dict:
    cues = parse_vtt((folder / "lesson.en.vtt").read_text())
    said = sum(len(c["text"].split()) for c in cues)
    segments = json.loads((folder / "segments.json").read_text())
    attached = sum(len(s["transcript"].split()) for s in segments)
    return {"subtitle_words": said, "attached_words": attached,
            "share": round(attached / said, 4) if said else 1.0}


def samples(video: Path, every: float, width: int = 480) -> list[tuple[float, np.ndarray]]:
    """One grey image every `every` seconds, the same size as the filter's images."""
    tmp = Path(tempfile.mkdtemp())
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"fps=1/{every},scale={width}:-2",
                    str(tmp / "s_%05d.png")], check=True)
    out = []
    for i, path in enumerate(sorted(tmp.glob("s_*.png"))):
        out.append(((i + 0.5) * every, gray(path, width)))
    shutil.rmtree(tmp)
    return out


def stable_background(images: list[np.ndarray], min_frames: int, gap: int, share: float = 0.8):
    """The video's background, kept only where it really never changes. The plain median also takes in
    whatever stays on screen more than half the time (the first lines of a log that grows, a code cell
    left on screen): those would no longer count as content. Here a pixel is background only when it
    is the same on `share` of the images; elsewhere the background is the video's most common grey."""
    page = background(images, min_frames)
    if page is None:
        return None
    stack = np.stack(images).astype(np.int16)
    stable = (np.abs(stack - page.astype(np.int16)) <= gap).mean(axis=0) >= share
    plain = int(np.bincount(page.ravel()).argmax())
    return np.where(stable, page, plain).astype(np.uint8)


def share_inside(sample: np.ndarray, slide: np.ndarray, page, gap: int, same: int,
                 ignore: np.ndarray | None = None) -> float:
    """The share of the sample's content (not background) that the slide shows at the same place."""
    return compare(sample, slide, page, gap, same, ignore)[0]


def compare(sample: np.ndarray, slide: np.ndarray, page, gap: int, same: int,
            ignore: np.ndarray | None = None) -> tuple[float, float]:
    """(share of the sample's content shown by the slide, share of the picture missing from the slide).
    `ignore`: pixels that do not count (a face on camera)."""
    if sample.shape != slide.shape:
        slide = cv2.resize(slide, (sample.shape[1], sample.shape[0]))
    content = ink(sample, gap, page)
    if ignore is not None:
        content &= ~ignore
    if content.sum() < 0.002 * content.size:              # an almost empty picture (black, fade)
        return 1.0, 0.0
    kept = np.abs(sample.astype(int) - slide.astype(int)) < same
    return float((kept & content).sum() / content.sum()), float((content & ~kept).sum() / content.size)


def face_mask(sample: np.ndarray) -> np.ndarray | None:
    """The instructor on camera: each face found, widened to the head and shoulders. None if no face."""
    big = cv2.resize(sample, (sample.shape[1] * 2, sample.shape[0] * 2))
    faces = FACES.detectMultiScale(big, scaleFactor=1.1, minNeighbors=6, minSize=(40, 40))
    if len(faces) == 0:
        return None
    mask = np.zeros(sample.shape, bool)
    for x, y, w, h in faces:
        x, y, w, h = x // 2, y // 2, w // 2, h // 2
        mask[max(0, y - h // 2): y + 2 * h, max(0, x - w): x + 2 * w] = True
    return mask


def screens_check(folder: Path, config: dict, every: float, covered: float) -> tuple[list[dict], int]:
    """Suspect moments: a sample whose content is not in the slide kept for that moment."""
    slides = json.loads((folder / "slides" / "slides.json").read_text())["segments"]
    images = {s["index"]: gray(folder / "slides" / s["image"]) for s in slides if s.get("image")}
    all_frames = [gray(p) for p in sorted((folder / "frames").glob("frame_*.png"))]
    page = stable_background(all_frames, config["background_min_frames"], config["ink_gap"])
    suspects, checked = [], 0
    for t, sample in samples(folder / "lesson.mp4", every):
        slide = next((s for s in slides if s["start"] <= t < s["end"]), slides[-1])
        if slide["kind"] != "slide":                       # instructor on camera: no screen to keep
            continue
        checked += 1
        gap, same = config["ink_gap"], config["same_pixel"]
        here, lost = compare(sample, images[slide["index"]], page, gap, same)
        if here < covered and lost >= SETTINGS["min_lost_area"]:
            faces = face_mask(sample)                      # a face on camera is not content to keep
            if faces is not None:
                here, lost = compare(sample, images[slide["index"]], page, gap, same, faces)
        if here >= covered or lost < SETTINGS["min_lost_area"]:
            continue                                        # shown, or only a cursor's worth is missing
        elsewhere = max((share_inside(sample, img, page, gap, same, faces), n) for n, img in images.items())
        suspects.append({"t": t, "slide": slide["index"], "share": round(here, 2),
                         "best_elsewhere": {"slide": elsewhere[1], "share": round(elsewhere[0], 2)},
                         "image": sample})
    return incidents(suspects, every, covered), checked


def incidents(suspects: list[dict], every: float, covered: float) -> list[dict]:
    """Consecutive suspect samples are one incident (an animation, a scrolling screen, a lost slide)."""
    groups: list[list[dict]] = []
    for s in suspects:
        if groups and s["t"] - groups[-1][-1]["t"] <= every * 1.5 and s["slide"] == groups[-1][-1]["slide"]:
            groups[-1].append(s)
        else:
            groups.append([s])
    out = []
    for g in groups:
        worst = min(g, key=lambda s: s["share"])
        shown_elsewhere = worst["best_elsewhere"]["share"] >= covered
        kind = "timing" if shown_elsewhere else "possibly lost"
        if kind == "possibly lost" and len(g) < SETTINGS["min_samples"]:
            kind = "brief"                                  # one sample only: likely the middle of a fade
        out.append({"from": g[0]["t"], "to": g[-1]["t"] + every, "slide": worst["slide"], "share": worst["share"],
                    "kind": kind,
                    "elsewhere": worst["best_elsewhere"], "image": worst["image"]})
    return out


def text_check(folder: Path, min_lost: int) -> list[dict]:
    """Words read on each removed image, missing from the slide that took its time."""
    data = json.loads((folder / "slides" / "slides.json").read_text())
    by_frame = {n: s for s in data["segments"] for n in s["from_frames"]}
    out = []
    for r in data["removed"]:
        if r["reason"].startswith("instructor"):
            continue
        kept = by_frame.get(r["n"])
        if not kept or not kept.get("image"):
            continue
        gone = set(w for w in words(folder / "frames" / r["file"]) if len(w) >= 4)
        there = set(words(folder / "slides" / kept["image"]))
        lost = sorted(gone - there)
        if len(lost) >= min_lost:
            out.append({"frame": r["n"], "file": r["file"], "slide": kept["index"], "lost": lost[:30],
                        "start": r["start"]})
    return out


# ---------------------------------------------------------------- report

def thumb(image, path: Path, width: int = 360) -> str:
    if isinstance(image, Path):
        image = cv2.imread(str(image))
    h = int(image.shape[0] * width / image.shape[1])
    cv2.imwrite(str(path), cv2.resize(image, (width, h)), [cv2.IMWRITE_JPEG_QUALITY, 80])
    return path.name


def verdict(result: dict) -> tuple[str, list[str]]:
    why = []
    if result["narration"]["share"] < 1.0:
        why.append(f"{result['narration']['subtitle_words'] - result['narration']['attached_words']} words of "
                   "narration not attached to any image")
    lost = [i for i in result["incidents"] if i["kind"] == "possibly lost"]
    if lost:
        why.append(f"{len(lost)} moment(s) whose screen may be lost")
    if result["text"]:
        why.append(f"{len(result['text'])} removed image(s) with text missing from the kept slide")
    why += result["filter_alerts"]
    brief = [i for i in result["incidents"] if i["kind"] == "brief"]
    if brief:
        why.append(f"{len(brief)} brief moment(s) not shown, one sample each (transitions, not counted)")
    timing = [i for i in result["incidents"] if i["kind"] == "timing"]
    if timing:
        why.append(f"{len(timing)} moment(s) shown by another slide than the one on screen (timing only)")
    serious = len(lost) + len(result["text"]) + (result["narration"]["share"] < 0.99)
    if serious == 0 and not result["filter_alerts"]:
        return ("green" if not timing and not brief else "orange"), why
    return ("orange" if serious <= SETTINGS["orange_max_incidents"] and result["narration"]["share"] >= 0.99
            else "red"), why


def write_report(folder: Path, name: str, result: dict) -> Path:
    out = OUT / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    e = html.escape
    slides = json.loads((folder / "slides" / "slides.json").read_text())["segments"]
    by_index = {s["index"]: s for s in slides}
    cards = []
    for k, i in enumerate(result["incidents"]):
        if i["kind"] != "possibly lost":
            continue
        a = thumb(i["image"], out / f"moment_{k}.jpg") if not isinstance(i["image"], str) else i["image"]
        b = thumb(folder / "slides" / by_index[i["slide"]]["image"], out / f"slide_{i['slide']}.jpg")
        cards.append(f"<div class=pair><figure><img src='{a}'><figcaption>{mmss(i['from'])}–{mmss(i['to'])} in the video"
                     f"</figcaption></figure><figure><img src='{b}'><figcaption>slide {i['slide']} kept for that moment "
                     f"(shows {i['share']:.0%} of it)</figcaption></figure><p class=q>Lost? yes / no</p></div>")
    for t in result["text"]:
        b = thumb(folder / "slides" / by_index[t["slide"]]["image"], out / f"slide_{t['slide']}.jpg")
        a = thumb(folder / "frames" / t["file"], out / f"removed_{t['frame']}.jpg")
        cards.append(f"<div class=pair><figure><img src='{a}'><figcaption>removed image #{t['frame']} "
                     f"({mmss(t['start'])})</figcaption></figure><figure><img src='{b}'><figcaption>slide {t['slide']} "
                     f"that took its time</figcaption></figure><p class=q>Words not found on the slide: "
                     f"{e(', '.join(t['lost']))}. Lost? yes / no</p></div>")
    colour, why = result["verdict"], result["why"]
    page = f"""<!doctype html><meta charset="utf-8"><title>{e(name)}</title>
<style>body{{font:15px/1.5 system-ui;max-width:1000px;margin:24px auto;padding:0 16px}}
.v{{display:inline-block;padding:6px 12px;border-radius:6px;font-weight:600}}
.green{{background:#dff3ef}} .orange{{background:#fff1d6}} .red{{background:#fde2dd}}
.pair{{display:grid;grid-template-columns:1fr 1fr;gap:12px;border-top:1px solid #ddd;padding:12px 0}}
.pair img{{width:100%;border:1px solid #ccc}} figure{{margin:0}} .q{{grid-column:1/-1;margin:0;font-weight:600}}</style>
<h1>{e(result['title'])}</h1><p class="v {colour}">{colour.upper()}</p>
<ul>{''.join(f'<li>{e(w)}</li>' for w in why) or '<li>nothing to check</li>'}</ul>
<p>{result['slides']} slides kept from {result['frames']} images · {result['checked']} moments checked (one every
{SETTINGS['sample_s']:.0f} s) · narration: {result['narration']['share']:.1%} of {result['narration']['subtitle_words']} words attached</p>
<h2>To check ({len(cards)})</h2>{''.join(cards) or '<p>Nothing: no screen and no text seem lost.</p>'}"""
    (out / "report.html").write_text(page)
    for i in result["incidents"]:
        i.pop("image", None)
    (out / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return out / "report.html"


def write_summary() -> None:
    rows = []
    for path in sorted(OUT.glob("*/result.json")):
        r = json.loads(path.read_text())
        rows.append(f"<tr class={r['verdict']}><td><a href='{html.escape(path.parent.name)}/report.html'>"
                    f"{html.escape(r['title'])}</a></td><td>{r['verdict'].upper()}</td>"
                    f"<td>{html.escape('; '.join(r['why']) or 'nothing to check')}</td></tr>")
    (OUT / "summary.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Extraction tests</title><style>body{font:15px system-ui;"
        "margin:24px}td{padding:8px;border-bottom:1px solid #ddd}.green td{background:#eef9f6}"
        ".orange td{background:#fff7e6}.red td{background:#fdeeea}</style><h1>Extraction tests</h1>"
        "<table><tr><th>Source</th><th>Verdict</th><th>Why</th></tr>" + "".join(rows) + "</table>")


# ---------------------------------------------------------------- run

def check_video(folder: Path, title: str, config: dict) -> dict:
    found, checked = screens_check(folder, config, SETTINGS["sample_s"], SETTINGS["covered"])
    slides = json.loads((folder / "slides" / "slides.json").read_text())
    result = {"title": title, "folder": str(folder), "narration": narration_check(folder), "incidents": found,
              "checked": checked, "text": text_check(folder, SETTINGS["lost_words"]),
              "filter_alerts": slides.get("alerts", []),
              "slides": sum(s["kind"] == "slide" for s in slides["segments"]),
              "frames": len(json.loads((folder / "frames" / "frames.json").read_text()))}
    result["verdict"], result["why"] = verdict(result)
    return result


def cleanup(folder: Path) -> int:
    freed = 0
    video = folder / "lesson.mp4"
    if video.exists():
        freed += video.stat().st_size
        video.unlink()
    frames = folder / "frames"
    if frames.exists():
        freed += sum(p.stat().st_size for p in frames.rglob("*") if p.is_file())
        shutil.rmtree(frames)
    return freed


def main() -> None:
    parser = argparse.ArgumentParser(description="Extraction test: one report per source, a summary for all")
    parser.add_argument("urls", nargs="+")
    parser.add_argument("--cleanup", action="store_true", help="delete lesson.mp4 and frames/ after each report")
    args = parser.parse_args()
    config = cfg.load()
    for url in args.urls:
        kind = detect_type(url)
        if kind not in ("youtube", "deeplearning_ai"):
            print(f"{url}: {kind} sources get their own report later; skipped")
            continue
        print(f"→ {url}", flush=True)
        entry = {"url": url}
        if kind == "deeplearning_ai":                      # only the lesson of the link, not the whole course
            from lesson_notes.course import list_lessons
            _, lessons = list_lessons(url)
            lesson_id = url.rstrip("/").split("/lesson/")[-1].split("/")[0]
            entry["lessons"] = [l["number"] for l in lessons if f"/lesson/{lesson_id}/" in l["url"] + "/"]
            if not entry["lessons"]:
                print(f"  this lesson was not found on the course page: skipped")
                continue
        try:
            units = ADAPTERS[kind](entry, config)
        except Exception as error:                         # one failing source never stops the others
            print(f"  failed: {error}")
            continue
        for unit in units:
            folder = Path(unit["folder"])
            result = check_video(folder, unit["meta"]["title"], config)
            report = write_report(folder, folder.name, result)
            print(f"  {result['verdict'].upper()}: {'; '.join(result['why']) or 'nothing to check'}\n  {report}")
            if args.cleanup:
                print(f"  cleanup: {cleanup(folder) / 1e6:.0f} MB freed")
            write_summary()
    print(f"Summary: {OUT / 'summary.html'}")


if __name__ == "__main__":
    sys.exit(main())
