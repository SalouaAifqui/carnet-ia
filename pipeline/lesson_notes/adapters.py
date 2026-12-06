"""Step 1 for every kind of source. Each adapter writes the same file, source.json:

{"meta": {"type", "platform", "title", "url", "course", "lesson"},
 "segments": [{"id": "S3", "start": "1:24" | null, "title": str | null,
               "images": ["relative/path.png", ...], "text": str, "kind": "speech" | "text"}]}

Videos (DeepLearning.AI lessons, YouTube): one segment per slide or screen, its image and what is
said while it is shown. Articles (web pages, arXiv): one segment per section, its text and figures.
Adding a kind of source = adding an adapter here; nothing after step 1 changes.
PDF files (a paper, a report) go through `article`, which recognises them by their content.
The type of a source can be left out of sources.yaml: `detect_type` finds it from the URL.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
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


def detect_type(url: str) -> str:
    """The adapter for a URL when sources.yaml gives no type."""
    host = urllib.parse.urlparse(url).netloc.lower()
    if host.endswith("youtube.com") or host == "youtu.be":
        return "youtube"
    if host == "learn.deeplearning.ai" and "/courses/" in url:
        return "deeplearning_ai"
    return "article"                                        # web pages, arXiv, PDF files


def subtitle_preference(language: str | None) -> list[str]:
    """Subtitles in the video's own language first (an automatic translation is worse), then English, then French."""
    lang = (language or "en")[:2].lower()
    return list(dict.fromkeys([lang, f"{lang}-orig", "en", "en-orig", "fr", "fr-orig"]))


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
    found = subprocess.run([sys.executable, "-m", "yt_dlp", "--skip-download", "--dump-json", "--no-playlist",
                            entry["url"]], capture_output=True, text=True)
    if found.returncode:
        raise StepError("YouTube refused or did not find the video: " + found.stderr.strip()[-300:])
    info = json.loads(found.stdout)
    name = f"{info['id']}-{slug(info['title'])[:60]}"
    folder = cfg.lesson_dir(config, "youtube", name)
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    if not (folder / "lesson.mp4").exists():
        print(f"  downloading {info['title']}…")
        # one subtitle language only, the best one the video has: asking for several made YouTube answer
        # "429 Too Many Requests" on the extra ones, which stopped the whole download
        have = set(info.get("subtitles") or {}) | set(info.get("automatic_captions") or {})
        lang = next((l for l in subtitle_preference(info.get("language")) if l in have), None)
        if not lang:
            raise StepError("This video has no subtitles in its language, English or French (not even automatic "
                            "ones): nothing to transcribe from.")
        for attempt in range(3):                            # subtitles first, retried after a pause if rate-limited
            subs = subprocess.run([sys.executable, "-m", "yt_dlp", entry["url"], "--skip-download", "--write-subs",
                                   "--write-auto-subs", "--sub-langs", lang, "--sub-format", "vtt", "--no-playlist",
                                   "-o", str(folder / "lesson.%(ext)s")], capture_output=True, text=True)
            if list(folder.glob("lesson.*.vtt")):
                break
            time.sleep(30 * (attempt + 1))
        got = subprocess.run([sys.executable, "-m", "yt_dlp", entry["url"], "-f", "bv*[height<=1080]+ba/b[height<=1080]",
                              "--merge-output-format", "mp4", "--no-playlist", "--no-progress",
                              "-o", str(folder / "lesson.%(ext)s")], capture_output=True, text=True)
        if got.returncode or not (folder / "lesson.mp4").exists():
            raise StepError("The video could not be downloaded: " + got.stderr.strip()[-300:])
        subtitles = {p.name[len("lesson."):-len(".vtt")]: p for p in folder.glob("lesson.*.vtt")}
        best = next((subtitles[lang] for lang in subtitle_preference(info.get("language")) if lang in subtitles), None)
        if not best:
            (folder / "lesson.mp4").unlink()                # so that a later run tries again
            raise StepError("This video has no subtitles in its language, English or French (not even automatic "
                            "ones): nothing to transcribe from.")
        if best.name != "lesson.en.vtt":                    # the next steps read lesson.en.vtt, whatever its language
            best.replace(folder / "lesson.en.vtt")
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
    arxiv = re.match(r"https?://arxiv\.org/(?:abs|pdf)/([0-9.]+(?:v\d+)?)", url)
    if arxiv:                                   # the HTML version keeps sections and figures, the PDF does not
        try:
            html_url = f"https://arxiv.org/html/{arxiv.group(1)}"
            _get(html_url)
        except Exception:
            html_url = None
        if html_url:
            shutil.rmtree(folder)
            unit = article({**entry, "url": html_url}, config)[0]
            source = Path(unit["folder"]) / "source.json"       # keep the URL of sources.yaml (labels, publisher)
            data = json.loads(source.read_text())
            data["meta"]["url"] = unit["meta"]["url"] = url
            source.write_text(json.dumps(data, indent=2, ensure_ascii=False))
            return [unit]
    raw = _get(url)
    if raw[:5] == b"%PDF-":
        return [_pdf(raw, url, host, folder)]
    page = raw.decode("utf-8", "replace")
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


def _pdf(data: bytes, url: str, host: str, folder: Path) -> dict:
    """A PDF: one segment per page, its text only (figures are not extracted); the references and
    what follows them are left out."""
    import io
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    segments = []
    for n, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        stop = re.search(r"^\s*(\d+\s+)?(references|bibliography)\s*$", text, re.I | re.M)
        if stop:
            text = text[:stop.start()]
        if text.strip():
            segments.append({"start": None, "title": f"Page {n}", "images": [], "text": text.strip(), "kind": "text"})
        if stop:
            break
    title = ((reader.metadata or {}).get("/Title") or next((l.strip() for s in segments[:1]
                                                             for l in s["text"].splitlines() if l.strip()), url))
    meta = {"type": "article", "platform": host, "url": url, "course": None, "lesson": None, "title": str(title)[:200]}
    return write_source(folder, meta, segments)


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
    """Download a figure as PNG, white margins cropped. SVG figures are rendered with cairosvg (any
    system, needs the cairo library) or else macOS Quick Look; without either they are left out."""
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
        try:
            import cairosvg
            cairosvg.svg2png(bytestring=data, write_to=str(target), output_width=1600)
        except Exception:                                   # no cairo here: try macOS Quick Look
            subprocess.run(["qlmanage", "-t", "-s", "1600", "-o", str(figures), str(svg)], capture_output=True)
            rendered = figures / f"fig_{n:02d}.svg.png"
            if rendered.exists():
                rendered.rename(target)
        svg.unlink()
        if not target.exists():
            print(f"    figure left out (SVG and no renderer): {url}")
            return None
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
