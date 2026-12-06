"""Experiment (not part of the pipeline): capture animated videos without losing screens.

Step 2 cuts a video where the picture changes abruptly (ffmpeg scene score). Videos made of fades and
continuous animations (3Blue1Brown) are hardly ever cut: one image then stands for a minute of
different screens. Here: one image every second, and a new image is kept only when what is on screen
is no longer contained in the last kept image. When the last kept image is contained in the new one
(a build, an animation that adds), the new one replaces it: the most complete state is kept.

    python -m tools.dense_capture <lesson folder> [--every 1] [--check-every 3]

Reads lesson.mp4 and lesson.en.vtt of a folder made by steps 1-4 (nothing there is changed), writes
output/dense-tests/<name>/ (slides/, segments.json, the report of tools.extraction_report checked at
OTHER instants than the capture, and random/: 12 random moments next to the image kept for them).
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from lesson_notes import config as cfg
from lesson_notes.align import align_lesson
from lesson_notes.filter import background, gray
from tools import extraction_report as report

OUT = cfg.ROOT / cfg.load()["output_dir"] / "dense-tests"


def candidates(video: Path, every: float, folder: Path) -> list[tuple[float, Path]]:
    """One image every `every` seconds, 960 px wide (enough to read a slide)."""
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"fps=1/{every},scale=960:-2",
                    "-q:v", "3", str(folder / "c_%05d.jpg")], check=True)
    return [((i + 0.5) * every, p) for i, p in enumerate(sorted(folder.glob("c_*.jpg")))]


def capture(cands: list[tuple[float, Path]], duration: float, config: dict, covered: float,
            min_hold: float = 2.0) -> list[dict]:
    """Keep a new image only when the screen is no longer contained in the last kept one."""
    grays = [gray(p) for _, p in cands]
    page = background(grays, config["background_min_frames"])
    gap, same = config["ink_gap"], config["same_pixel"]
    half = (cands[1][0] - cands[0][0]) / 2 if len(cands) > 1 else 0.5
    kept, current, start = [], 0, 0.0                       # a state starts with its first sample
    for i in range(1, len(cands)):
        if report.share_inside(grays[i], grays[current], page, gap, same) >= covered:
            continue                                        # nothing new on screen
        if report.share_inside(grays[current], grays[i], page, gap, same) >= covered:
            current = i                                     # a build: the new image shows it all, and more
            continue
        end = cands[i][0] - half
        kept.append({"time": cands[current][0], "file": cands[current][1], "start": start, "end": end})
        current, start = i, end
    kept.append({"time": cands[current][0], "file": cands[current][1], "start": start, "end": duration})
    return drop_transitions(kept, min_hold)


def drop_transitions(kept: list[dict], min_hold: float) -> list[dict]:
    """A state on screen for less than `min_hold` seconds is a transition (the middle of a fade):
    its time goes to the next image."""
    out, holds = [], [k["end"] - k["start"] for k in kept]
    for i, k in enumerate(kept):
        if holds[i] < min_hold and i + 1 < len(kept):
            kept[i + 1]["start"] = k["start"]
            continue
        out.append(k)
    return out


def build(folder: Path, out: Path, kept: list[dict]) -> None:
    """A folder in the pipeline's format, so the same report and alignment run on it."""
    if out.exists():
        shutil.rmtree(out)
    (out / "slides").mkdir(parents=True)
    (out / "frames").mkdir()
    (out / "lesson.mp4").symlink_to(folder / "lesson.mp4")
    shutil.copy(folder / "lesson.en.vtt", out / "lesson.en.vtt")
    segments, frames = [], []
    for k, x in enumerate(kept, 1):
        name = f"slide_{k:03d}.jpg"
        shutil.copy(x["file"], out / "slides" / name)
        shutil.copy(x["file"], out / "frames" / f"frame_{k:04d}.jpg")
        segments.append({"index": k, "kind": "slide", "start": round(x["start"], 2), "end": round(x["end"], 2),
                         "from_frames": [k], "words": 0, "image": name})
        frames.append({"file": f"frame_{k:04d}.jpg", "start": x["start"], "end": x["end"], "time": x["time"]})
    (out / "slides" / "slides.json").write_text(json.dumps({"segments": segments, "removed": [], "alerts": []}))
    (out / "frames" / "frames.json").write_text(json.dumps(frames))
    align_lesson(out)


def random_moments(out: Path, cands: list[tuple[float, Path]], kept: list[dict], n: int = 12, seed: int = 7):
    """n random instants, each next to the image kept for it: to check by eye that nothing is lost."""
    pick = sorted(random.Random(seed).sample(range(len(cands)), min(n, len(cands))))
    target = out / "random"
    target.mkdir(exist_ok=True)
    rows = []
    for i in pick:
        t, path = cands[i]
        slide = next((k for k in kept if k["start"] <= t < k["end"]), kept[-1])
        a, b = cv2.imread(str(path)), cv2.imread(str(slide["file"]))
        b = cv2.resize(b, (a.shape[1], a.shape[0]))
        rows.append(np.hstack([a, np.full((a.shape[0], 12, 3), 255, np.uint8), b]))
        cv2.imwrite(str(target / f"t{int(t):05d}.jpg"), cv2.resize(rows[-1], (960, int(960 * a.shape[0] / (2 * a.shape[1] + 12)))))
    return [f"{int(cands[i][0])}s" for i in pick]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--every", type=float, default=1.0)
    parser.add_argument("--check-every", type=float, default=1.5)
    parser.add_argument("--covered", type=float, default=0.85)
    parser.add_argument("--min-hold", type=float, default=2.0, help="shorter states are transitions")
    args = parser.parse_args()
    config = cfg.load()
    folder = args.folder.resolve()
    duration = json.loads((folder / "manifest.json").read_text())["download"]["duration_s"]
    tmp = Path(tempfile.mkdtemp(prefix="dense-"))
    try:
        cands = candidates(folder / "lesson.mp4", args.every, tmp)
        kept = capture(cands, duration, config, args.covered, args.min_hold)
        out = OUT / folder.name
        build(folder, out, kept)
        report.SETTINGS["sample_s"] = args.check_every          # checked at other instants than the capture
        report.SETTINGS["min_samples"] = 2                      # a lost screen lasts 2 samples or more
        result = report.check_video(out, folder.name + " (dense capture)", config)
        page = report.write_report(out, folder.name + "-dense", result)
        times = random_moments(out, cands, kept)
    finally:
        shutil.rmtree(tmp)
        (OUT / folder.name / "lesson.mp4").unlink(missing_ok=True)
    old = json.loads((folder / "slides" / "slides.json").read_text())
    summary = {"video": folder.name, "duration_min": round(duration / 60, 1),
               "images_before": sum(s["kind"] == "slide" for s in old["segments"]), "images_dense": len(kept),
               "verdict": result["verdict"], "why": result["why"],
               "possibly_lost": sum(i["kind"] == "possibly lost" for i in result["incidents"]),
               "timing": sum(i["kind"] == "timing" for i in result["incidents"]),
               "brief": sum(i["kind"] == "brief" for i in result["incidents"]),
               "narration": result["narration"]["share"], "random_moments": times, "report": str(page)}
    (OUT / folder.name / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
