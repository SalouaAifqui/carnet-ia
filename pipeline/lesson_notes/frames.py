"""Step 2 (free): cut the video at each change of picture (ffmpeg scene score), one complete image per segment."""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path


def scene_changes(video: Path, threshold: float) -> tuple[list[float], float]:
    """Times where the picture changes more than `threshold` (ffmpeg's scene score), and the duration."""
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(video),
                             "-vf", f"select='gt(scene\\,{threshold})',showinfo", "-f", "null", "-"],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError("ffmpeg failed:\n" + result.stderr[-800:])
    times = [float(t) for t in re.findall(r"pts_time:\s*([0-9.]+)", result.stderr)]
    duration = re.search(r"Duration: (\d+):(\d+):([\d.]+)", result.stderr)
    total = int(duration.group(1)) * 3600 + int(duration.group(2)) * 60 + float(duration.group(3))
    return times, total


class DiskFull(RuntimeError):
    """Not enough free space: stop before filling the disk."""


def check_disk(path: Path, min_free_gb: float) -> None:
    free = shutil.disk_usage(path).free / 1e9
    if free < min_free_gb:
        raise DiskFull(f"Only {free:.1f} GB free on the disk (minimum {min_free_gb} GB): stopped. "
                       "Free some space, or delete lessons in output/ you no longer need.")


def thin(cuts: list[float], min_gap: float) -> list[float]:
    """At most one change every `min_gap` seconds: a scrolling notebook or terminal changes the
    picture every second, which is not a new slide."""
    kept: list[float] = []
    for t in cuts:
        if t >= min_gap and (not kept or t - kept[-1] >= min_gap):
            kept.append(t)
    return kept


def extract_frames(folder: Path, threshold: float, before_next: float = 0.5, min_gap: float = 4.0,
                   max_frames: int = 150, min_free_gb: float = 1.5) -> dict:
    """Cut the video into segments at each change of picture, and keep ONE image per segment,
    taken just before the next change: slides that build up step by step are then complete.
    Writes frames/frame_0001.png…, frames/frames.json (file, start, end, time of the image)
    and frames/index.html (a page to look at them)."""
    video = folder / "lesson.mp4"
    out = folder / "frames"
    if out.exists():
        shutil.rmtree(out)                      # a new threshold gives a new set of images
    out.mkdir()
    check_disk(folder, min_free_gb)
    raw, total = scene_changes(video, threshold)
    cuts = thin(raw, min_gap)
    if len(cuts) + 1 > max_frames:
        raise RuntimeError(f"{len(cuts) + 1} images for this lesson (maximum {max_frames}): stopped. "
                           "Raise scene_threshold or min_gap_s in config.")
    starts = [0.0] + cuts
    ends = cuts + [total]
    frames = []
    for i, (start, end) in enumerate(zip(starts, ends), 1):
        last = i == len(starts)
        at = max(start, end - (3.0 if last else before_next))   # the video ends with a fade to black
        if i % 20 == 0:
            check_disk(folder, min_free_gb)
        name = f"frame_{i:04d}.png"
        subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-i", str(video), "-frames:v", "1",
                        "-y", str(out / name)], check=True)
        frames.append({"file": name, "start": round(start, 2), "end": round(end, 2), "time": round(at, 2)})
    (out / "frames.json").write_text(json.dumps(frames, indent=2))
    write_gallery(out, frames, threshold, chapters(folder))
    return {"threshold": threshold, "min_gap_s": min_gap, "raw_changes": len(raw), "count": len(frames),
            "bytes": sum((out / f["file"]).stat().st_size for f in frames)}


def chapters(folder: Path) -> list[tuple[float, str]]:
    path = folder / "chapters.vtt"
    if not path.exists():
        return []
    found = re.findall(r"(\d+):(\d+):([\d.]+) -->.*\n(.+)", path.read_text())
    return [(int(h) * 3600 + int(m) * 60 + float(s), title.strip()) for h, m, s, title in found]


def mmss(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def write_gallery(out: Path, frames: list[dict], threshold: float, chapter_list: list) -> None:
    """A local page with every image, its number and its time, under the chapter it belongs to."""
    rows, current = [], None
    for i, frame in enumerate(frames, 1):
        title = next((t for start, t in reversed(chapter_list) if start <= frame["start"]), None)
        if title != current and title:
            rows.append(f"<h2>{html.escape(title)}</h2>")
            current = title
        rows.append(f'<figure><a href="{frame["file"]}"><img src="{frame["file"]}" loading="lazy"></a>'
                    f'<figcaption>#{i} · {mmss(frame["start"])}–{mmss(frame["end"])}</figcaption></figure>')
    page = f"""<!doctype html><meta charset="utf-8"><title>Frames</title>
<style>body{{font:14px system-ui;margin:24px;background:#f6f7f9}} h2{{grid-column:1/-1;margin:24px 0 4px}}
main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}}
figure{{margin:0;background:#fff;border:1px solid #ddd;border-radius:8px;overflow:hidden}}
img{{width:100%;display:block}} figcaption{{padding:6px 10px;color:#555}}</style>
<h1>{len(frames)} images · scene threshold {threshold}</h1><main>{''.join(rows)}</main>"""
    (out / "index.html").write_text(page)
