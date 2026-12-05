"""Step 1 (free): the video, its English subtitles and its chapters (browser cookies only if the stream needs a login)."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"


class StepError(RuntimeError):
    """A clear, actionable message for the person running the tool."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def probe(video: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                          "-of", "json", str(video)], capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    picture = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"duration_s": round(float(data["format"]["duration"]), 1),
            "width": picture.get("width"), "height": picture.get("height")}


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
        return r.read()


def find_in_page(page_url: str) -> dict:
    """The lesson page lists its stream, its subtitle files and its chapters: read them from it."""
    html = _get(page_url).decode("utf-8", "replace")
    links = sorted(set(re.findall(r'https://[^"\'\s\\]+\.(?:m3u8|vtt)(?:\?[^"\'\s\\]*)?', html)))
    found = {"m3u8": next((u for u in links if u.split("?")[0].endswith("master.m3u8")), None)
             or next((u for u in links if ".m3u8" in u), None),
             "subtitles": next((u for u in links if "/subtitle/eng/" in u), None),
             "chapters": next((u for u in links if "/chapters/" in u), None)}
    if not found["m3u8"]:
        raise StepError("No video stream found in the page. Copy the .m3u8 link from the Network tab "
                        "and use --m3u8 instead.")
    return found


def download(m3u8: str, folder: Path, browser: str | None, langs: str,
             subtitles_url: str | None = None, chapters_url: str | None = None) -> dict:
    """Download lesson.mp4 and lesson.en.vtt into `folder`. Returns what was written."""
    folder.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "yt_dlp", m3u8,
               "--merge-output-format", "mp4", "--no-playlist", "--no-progress",
               "-o", str(folder / "lesson.%(ext)s")]
    if browser:                                   # only when the stream needs the logged-in session
        command += ["--cookies-from-browser", browser]
    if not subtitles_url:                         # subtitles inside the stream
        command += ["--write-subs", "--sub-langs", langs, "--sub-format", "vtt/best", "--convert-subs", "vtt"]
    result = subprocess.run(command, capture_output=True, text=True)
    log = (result.stdout + result.stderr)
    (folder / "download.log").write_text(log)
    if "DRM" in log:
        raise StepError("This stream is DRM-protected: the tool stops here (it does not bypass protections).")
    if result.returncode != 0:
        last = [line for line in log.splitlines() if "ERROR" in line][-1:] or log.splitlines()[-3:]
        raise StepError("yt-dlp failed (the .m3u8 link may have expired: copy a fresh one from the "
                        "Network tab).\n" + "\n".join(last))

    video = folder / "lesson.mp4"
    if not video.exists():
        raise StepError(f"No video was written. See {folder / 'download.log'}.")
    if subtitles_url:
        (folder / "lesson.en.vtt").write_bytes(_get(subtitles_url))
    if chapters_url:
        (folder / "chapters.vtt").write_bytes(_get(chapters_url))
    subtitles = sorted(p for p in folder.glob("lesson*.vtt"))
    if not subtitles:
        raise StepError("The video was downloaded but the stream has no English subtitles. "
                        "Transcription (Whisper) is not part of this tool yet.")
    vtt = folder / "lesson.en.vtt"
    if subtitles[0] != vtt:
        subtitles[0].rename(vtt)

    info = probe(video)
    return {"video": video.name, "subtitles": vtt.name,
            "video_bytes": video.stat().st_size, "video_sha256": sha256(video),
            "subtitles_sha256": sha256(vtt), "subtitle_cues": vtt.read_text().count("-->"),
            "chapters": [l for l in (folder / "chapters.vtt").read_text().splitlines()
                         if l.strip() and "-->" not in l and l.strip() != "WEBVTT" and not l.strip().isdigit()]
                        if (folder / "chapters.vtt").exists() else [], **info}
