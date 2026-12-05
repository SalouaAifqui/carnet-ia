"""Step 1 for every kind of source. Each adapter writes the same file, source.json:

{"meta": {"type", "platform", "title", "url", "course", "lesson"},
 "segments": [{"id": "S3", "start": "1:24" | null, "title": str | null,
               "images": ["relative/path.png", ...], "text": str, "kind": "speech" | "text"}]}

Videos (DeepLearning.AI lessons, YouTube): one segment per slide or screen, its image and what is
said while it is shown. Articles (web pages, arXiv): one segment per section, its text and figures.
Adding a kind of source = adding an adapter here; nothing after step 1 changes.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

from bs4 import BeautifulSoup
from PIL import Image, ImageOps

from . import config as cfg
from .course import list_lessons, slug
from .download import StepError, _get, find_in_page, probe
from .frames import chapters, mmss

SKIP_SECTIONS = re.compile(r"^(\d+\s+)?(references|bibliography|instructions for reporting errors|"
                           r"terms of use|license)\b", re.I)


def write_source(folder: Path, meta: dict, segments: list[dict]) -> dict:
    for i, s in enumerate(segments, 1):
        s["id"] = f"S{i}"
    (folder / "source.json").write_text(json.dumps({"meta": meta, "segments": segments}, indent=2,
                                                   ensure_ascii=False))
    return {"folder": str(folder), "meta": meta, "segments": len(segments),
            "images": sum(len(s["images"]) for s in segments),
            "words": sum(len(s["text"].split()) for s in segments)}


# ---------------------------------------------------------------- videos

def video_segments(folder: Path) -> list[dict]:
    """The aligned segments of a video folder (steps 2-4 done) in the common format."""
    titles = chapters(folder)
    out = []
    for s in json.loads((folder / "segments.json").read_text()):
        chapter = next((t for start, t in reversed(titles) if start <= s["start"] + 0.5), None)
        out.append({"start": mmss(s["start"]), "title": chapter, "images": [s["image"]] if s["image"] else [],
                    "text": s["transcript"], "kind": "speech"})
    return out


def deeplearning_ai(entry: dict, config: dict) -> list[dict]:
    """A DeepLearning.AI course (lessons: all) or a list of lesson numbers. One unit per lesson."""
    from .__main__ import run_lesson                      # steps 1-4 of the video pipeline
    course, lessons = list_lessons(entry["url"])
    wanted = entry.get("lessons", "all")
    units = []
    for lesson in lessons:
        if wanted != "all" and lesson["number"] not in wanted:
            continue
        print(f"  [{lesson['number']}/{len(lessons)}] {lesson['name']}")
        try:
            links = find_in_page(lesson["url"])
        except StepError:
            print("    no video (lab, quiz or reading): skipped")
            continue
        if not run_lesson(config, course, lesson["name"], links, lesson["url"], None, False, 4):
            continue
        folder = cfg.lesson_dir(config, course, lesson["name"])
        meta = {"type": "deeplearning_ai", "platform": "DeepLearning.AI", "url": lesson["url"],
                "course": course, "lesson": lesson["name"], "title": lesson["name"][3:].replace("-", " ")}
        units.append(write_source(folder, meta, video_segments(folder)))
    return units


def youtube(entry: dict, config: dict) -> list[dict]:
    """A YouTube video: the video (1080p at most), English subtitles (automatic if needed), chapters."""
    from .__main__ import run_lesson
    info = json.loads(subprocess.run([sys.executable, "-m", "yt_dlp", "--skip-download", "--dump-json",
                                      entry["url"]], capture_output=True, text=True, check=True).stdout)
    name = f"{info['id']}-{slug(info['title'])[:60]}"
    folder = cfg.lesson_dir(config, "youtube", name)
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    if not (folder / "lesson.mp4").exists():
        print(f"  downloading {info['title']}…")
        subprocess.run([sys.executable, "-m", "yt_dlp", entry["url"], "-f", "bv*[height<=1080]+ba/b[height<=1080]",
                        "--merge-output-format", "mp4", "--write-subs", "--write-auto-subs", "--sub-langs", "en",
                        "--sub-format", "vtt", "--no-playlist", "--no-progress",
                        "-o", str(folder / "lesson.%(ext)s")], check=True, capture_output=True)
        chapter_list = info.get("chapters") or []
        (folder / "chapters.vtt").write_text("WEBVTT\n\n" + "".join(
            f"{_ts(c['start_time'])} --> {_ts(c['end_time'])}\n{c['title']}\n\n" for c in chapter_list))
        video = probe(folder / "lesson.mp4")
        manifest["download"] = {**video, "video_bytes": (folder / "lesson.mp4").stat().st_size,
                                "subtitle_cues": (folder / "lesson.en.vtt").read_text().count("-->"),
                                "chapters": [c["title"] for c in chapter_list], "source": entry["url"]}
        manifest_path.write_text(json.dumps(manifest, indent=2))
    if not run_lesson(config, "youtube", name, {}, entry["url"], None, False, 4):
        return []
    meta = {"type": "youtube", "platform": f"YouTube · {info.get('channel')}", "url": entry["url"],
            "course": None, "lesson": None, "title": info["title"]}
    return [write_source(folder, meta, video_segments(folder))]


def _ts(seconds: float) -> str:
    return f"{int(seconds // 3600):02d}:{int(seconds % 3600 // 60):02d}:{seconds % 60:06.3f}"


# ---------------------------------------------------------------- articles

def article(entry: dict, config: dict) -> list[dict]:
    """A web page or an arXiv paper: one segment per section, with its text and its figures.
    When the page offers a Markdown version (<link rel="alternate" type="text/markdown">), it is used."""
    url = entry["url"]
    host = urllib.parse.urlparse(url).netloc
    folder = cfg.lesson_dir(config, "articles", slug(host + "-" + urllib.parse.urlparse(url).path)[:80])
    figures = folder / "figures"
    if (folder / "source.json").exists() and not entry.get("refresh"):
        # fetched once: a page can change slightly at each fetch, which would recompute the whole unit
        data = json.loads((folder / "source.json").read_text())
        return [{"folder": str(folder), "meta": data["meta"], "segments": len(data["segments"]),
                 "images": sum(len(s["images"]) for s in data["segments"]),
                 "words": sum(len(s["text"].split()) for s in data["segments"])}]
    if folder.exists():
        shutil.rmtree(folder)
    figures.mkdir(parents=True)
    page = _get(url).decode("utf-8", "replace")
    soup = BeautifulSoup(page, "html.parser")
    title = (soup.title.string or url).strip() if soup.title else url
    markdown = soup.find("link", rel="alternate", type="text/markdown")
    if markdown:
        segments = _markdown_sections(_get(urllib.parse.urljoin(url, markdown["href"])).decode("utf-8", "replace"),
                                      url, figures)
    else:
        segments = _html_sections(soup, url, figures)
    segments = [s for s in segments if s["text"].strip() or s["images"]]
    meta = {"type": "article", "platform": host, "url": url, "course": None, "lesson": None, "title": title}
    return [write_source(folder, meta, segments)]


def _markdown_sections(text: str, base: str, figures: Path) -> list[dict]:
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)   # page metadata (front matter), not content
    segments, current = [], {"start": None, "title": None, "images": [], "text": "", "kind": "text"}
    for line in text.splitlines():
        heading = re.match(r"^(#{1,4})\s+(.*)", line)
        if heading:
            segments.append(current)
            current = {"start": None, "title": heading.group(2).strip(), "images": [], "text": "", "kind": "text"}
            continue
        for alt, src in re.findall(r"!\[([^\]]*)\]\(([^)\s]+)", line):
            path = _save_figure(urllib.parse.urljoin(base, src), figures)
            if path:
                current["images"].append(path)
        current["text"] += re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line) + "\n"
    segments.append(current)
    return [s for s in segments if not (s["title"] and SKIP_SECTIONS.match(s["title"]))]


def _html_sections(soup: BeautifulSoup, base: str, figures: Path) -> list[dict]:
    root = soup.find("article") or soup.find("main") or soup.body
    for math in root.find_all("math"):                          # formulas: keep their LaTeX
        math.replace_with(f" ${math.get('alttext', '')}$ ")
    for junk in root.find_all(["script", "style", "nav", "footer", "button"]):
        junk.decompose()
    blocks = root.find_all(["h1", "h2", "h3", "h4", "p", "li", "table", "figure", "pre", "blockquote"])
    block_set = set(map(id, blocks))
    segments, current, skipping = [], {"start": None, "title": None, "images": [], "text": "", "kind": "text"}, False
    for b in blocks:
        if any(id(p) in block_set for p in b.parents) and b.name not in ("h1", "h2", "h3", "h4"):
            continue                                            # already taken with its parent
        if b.name in ("h1", "h2", "h3", "h4"):
            heading = " ".join(b.get_text(" ").split())
            skipping = bool(SKIP_SECTIONS.match(heading))
            segments.append(current)
            current = {"start": None, "title": heading, "images": [], "text": "", "kind": "text"}
            continue
        if skipping:
            continue
        if b.name == "figure" and not b.find("table"):
            for media in b.find_all(["img", "object"]):
                src = media.get("src") or media.get("data")
                path = _save_figure(urllib.parse.urljoin(base, src), figures) if src else None
                if path:
                    current["images"].append(path)
            caption = b.find("figcaption")
            if caption:
                current["text"] += "[Figure] " + " ".join(caption.get_text(" ").split()) + "\n\n"
            continue
        if b.name == "table" or (b.name == "figure" and b.find("table")):
            caption = b.find("figcaption")
            rows = [" | ".join(" ".join(c.get_text(" ").split()) for c in tr.find_all(["td", "th"]))
                    for tr in b.find_all("tr")]
            current["text"] += ("[Table] " + (" ".join(caption.get_text(" ").split()) if caption else "") + "\n"
                                + "\n".join(rows) + "\n\n")
            continue
        current["text"] += " ".join(b.get_text(" ").split()) + "\n\n"
    segments.append(current)
    return segments


def _save_figure(url: str, figures: Path) -> str | None:
    """Download a figure as PNG (SVG rendered with macOS Quick Look), white margins cropped."""
    if url.startswith("data:") or re.search(r"logo|icon", url, re.I):
        return None
    n = len(list(figures.glob("fig_*.png"))) + 1
    target = figures / f"fig_{n:02d}.png"
    try:
        data = _get(url)
    except Exception:
        return None
    if url.split("?")[0].endswith(".svg") or data.lstrip()[:5] in (b"<?xml", b"<svg "):
        svg = figures / f"fig_{n:02d}.svg"
        svg.write_bytes(data)
        subprocess.run(["qlmanage", "-t", "-s", "1600", "-o", str(figures), str(svg)], capture_output=True)
        rendered = figures / f"fig_{n:02d}.svg.png"
        if not rendered.exists():
            return None
        rendered.rename(target)
        svg.unlink()
    else:
        raw = figures / f"fig_{n:02d}.raw"
        raw.write_bytes(data)
        try:
            Image.open(raw).convert("RGB").save(target)
        except Exception:
            raw.unlink()
            return None
        raw.unlink()
    image = Image.open(target).convert("RGB")
    box = ImageOps.invert(image).getbbox()                      # crop the white margins
    if box:
        image.crop((max(box[0] - 20, 0), max(box[1] - 20, 0), box[2] + 20, box[3] + 20)).save(target)
    return f"figures/{target.name}"


ADAPTERS = {"deeplearning_ai": deeplearning_ai, "youtube": youtube, "article": article}
