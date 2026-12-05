"""The lessons of a course, in the order of the course page."""
from __future__ import annotations

import re
from urllib.parse import unquote

from .download import _get


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", unquote(text).lower()).strip("-")


def list_lessons(course_url: str) -> tuple[str, list[dict]]:
    """(course slug, [{number, name, url}]) — every lesson linked from the course page, in order."""
    course_url = course_url.split("?")[0].rstrip("/")
    match = re.search(r"/courses/([^/]+)", course_url)
    if not match:
        raise ValueError("Expected a course URL like https://learn.deeplearning.ai/courses/<course>")
    course = match.group(1)
    base = course_url[:course_url.index(f"/courses/{course}") + len(f"/courses/{course}")]
    html = _get(base).decode("utf-8", "replace")
    seen, lessons = set(), []
    for m in re.finditer(rf'/courses/{re.escape(course)}/lesson/([a-z0-9]+)/([^"\'?#\\\s<]+)', html):
        if m.group(1) in seen:
            continue
        seen.add(m.group(1))
        lessons.append({"number": len(lessons) + 1, "name": f"{len(lessons) + 1:02d}-{slug(m.group(2))}",
                        "url": f"{base}/lesson/{m.group(1)}/{m.group(2)}"})
    return course, lessons
