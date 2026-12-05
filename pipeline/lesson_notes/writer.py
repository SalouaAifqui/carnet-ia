"""Steps 7-8 helpers: the writer's input, the page file, the code checks and the test site.

The model writes the page body only. The front matter (concepts, sources) and the Sources section
are assembled by code from the concepts' sources, so traceability never depends on the model.
The test site is built in output/runs/<thread>/site: the real site is never touched in phase A.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import yaml

from .plan import label

import shutil as _shutil
_LOCAL_QUARTO = Path.home() / ".local/share/quarto-pkg/quarto-core.pkg/Payload/bin/quarto"
QUARTO = _LOCAL_QUARTO if _LOCAL_QUARTO.exists() else Path(_shutil.which("quarto") or "quarto")


def page_units(page: dict, concepts: dict, publisher=None) -> list[dict]:
    """Every concept of a page (groups expanded), with its source label and, when sources.yaml gives
    it, who is behind the source (`publisher`: a function source → text or None)."""
    units = []
    for c in page["concepts"]:
        for cid in c.get("merges") or [c["id"]]:
            if cid in concepts:
                u = concepts[cid]
                units.append({"id": cid, "label": label(u["source"]), "title": u.get("title"), "type": u.get("type"),
                              "summary": u.get("summary"), "content": u.get("content", ""),
                              "who": publisher(u["source"]) if publisher else None})
    return units


def section_outline(page: dict, pages: list[dict]) -> list[dict]:
    """The pages of the page's section in reading order: title, file name, concepts, and where the
    page itself sits. Known at plan time, so every page of a batch gets it."""
    same = sorted((p for p in pages if p.get("section") == page.get("section")), key=lambda p: p.get("order", 0))
    return [{"title": p["title"], "file": Path(p["path"]).name, "current": p is page,
             "concepts": [c.get("title") for c in p.get("concepts", [])]} for p in same]


def writer_input(page: dict, units: list[dict], section_path: str, outline: list[dict]) -> str:
    lines, seen = [], False
    for n, p in enumerate(outline, 1):
        where = "THIS PAGE" if p["current"] else ("after yours" if seen else "before yours, already read")
        seen = seen or p["current"]
        lines.append(f"{n}. {p['title']} ({p['file']}) [{where}]: " + "; ".join(t for t in p["concepts"] if t))
    head = (f"PAGE: {page['title']}\nKIND: {page.get('kind', 'notion')}\nPLACE IN THE SITE: {section_path}\n"
            f"SECTION OUTLINE (reading order):\n" + ("\n".join(lines) or "only this page") + "\n\nKNOWLEDGE UNITS:\n")
    return head + "\n\n".join(f"### [{u['label']}] {u['title']} ({u['type']})"
                              + (f"\nWHO SAYS IT: {u['who']}" if u.get("who") else "")
                              + f"\n{u['summary']}\n\n{u['content']}" for u in units)


def units_text(units: list[dict]) -> str:
    return "\n\n".join(f"[{u['label']}] {u['title']}" + (f" (WHO SAYS IT: {u['who']})" if u.get("who") else "")
                       + f"\n{u['content']}" for u in units)


def link_checks(body: str, allowed: set[str]) -> list[dict]:
    """Links to other pages must point to a page of the section outline (no invented page)."""
    issues = []
    for target in re.findall(r"\]\(([^)\s#]+\.qmd)(?:#[^)]*)?\)", body):
        if Path(target).name not in allowed or "/" in target:
            issues.append({"type": "format", "severity": "critical",
                           "explanation": f"link to a page that is not in the section outline: {target}",
                           "source_quote": None, "output_quote": target})
    return issues


CONTROL = re.compile(r"<!--\s*NUMBERS(.*?)-->", re.S)
FIGURE = re.compile(r"^:::\s*\{\.figure-request\}\s*\n(.*?)\n:::\s*$", re.S | re.M)
NUMBER = re.compile(r"(?<![\w.\-/])[-\u2212+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|(?<![\w.\-/])[-\u2212+]?\d+(?:\.\d+)?%?")


def control_rows(draft: str) -> list[dict]:
    """The writer's control table: one line per number (number, what it measures, where it comes from)."""
    m = CONTROL.search(draft)
    rows = []
    for line in (m.group(1).splitlines() if m else []):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and not set(cells[0]) <= set("-: ") and cells[0].lower() != "number":
            rows.append({"number": cells[0], "measures": cells[1], "source": cells[2]})
    return rows


def figure_requests(draft: str) -> list[dict]:
    """The diagrams the writer asked for: what each must show, and its caption."""
    out = []
    for m in FIGURE.finditer(draft):
        text = m.group(1).strip()
        caption = re.search(r"^\s*Caption:\s*(.+)$", text, re.M)
        out.append({"block": m.group(0), "request": re.sub(r"^\s*Caption:.*$", "", text, flags=re.M).strip(),
                    "caption": caption.group(1).strip() if caption else ""})
    return out


def reader_text(draft: str) -> str:
    """The page as a reader gets it, in words: no control table, each diagram request as its description.
    A page without either is returned unchanged (its cached header and sketch stay valid)."""
    if not CONTROL.search(draft) and not FIGURE.search(draft):
        return draft
    text = CONTROL.sub("", draft)
    for f in figure_requests(text):
        text = text.replace(f["block"], f["request"])
    return text.strip()


def checked_text(draft: str) -> str:
    """What the code checks read: no control table and no diagram request."""
    text = CONTROL.sub("", draft)
    for f in figure_requests(text):
        text = text.replace(f["block"], "")
    return text


def publish_body(draft: str, figures: dict) -> str:
    """The body that goes online: no control table; each diagram request replaced by its sketch."""
    text = CONTROL.sub("", draft)
    for f in figure_requests(text):
        spec = figures.get(f["request"])
        text = text.replace(f["block"], sketch_block({**spec, "caption": f["caption"] or spec.get("caption", "")})
                            if spec else "")
    return text.strip()


def numbers_in(text: str) -> list[str]:
    text = re.sub(r"\]\([^)]*\)", "]", text)                 # link targets are not numbers of the page
    text = re.sub(r"\[\^\d+\]", "", text)                    # footnote marks
    found = []
    for raw in NUMBER.findall(text):
        n = raw.replace("\u2212", "-").replace(",", "").lstrip("+").rstrip("%")
        try:
            value = float(n)
        except ValueError:
            continue
        if value.is_integer() and 0 <= abs(value) <= 10:     # small counts are written as words or are trivial
            continue
        found.append(n)
    return found


def number_checks(draft: str, units: str) -> list[dict]:
    """Every number of the page must be written in the units (no number computed by the writer), and
    every number must be listed in the control table."""
    body = checked_text(draft)
    known = set()
    for n in numbers_in(units):
        known.add(n.lstrip("-"))
        known.add(n.lstrip("-").rstrip("0").rstrip(".") if "." in n else n.lstrip("-"))
    issues = []
    unknown = sorted({n for n in numbers_in(body)
                      if n.lstrip("-") not in known and (n.lstrip("-").rstrip("0").rstrip(".") if "." in n else n) not in known})
    if unknown:
        issues.append({"type": "number", "severity": "critical",
                       "explanation": "numbers not written in the sources (computed, estimated or invented): "
                                      + ", ".join(unknown[:8]), "source_quote": None, "output_quote": unknown[0]})
    listed = {n.lstrip("-") for r in control_rows(draft) for n in numbers_in(r["number"]) or [r["number"].lstrip("+-\u2212")]}
    unlisted = sorted({n.lstrip("-") for n in numbers_in(body)} - listed)
    if unlisted:
        issues.append({"type": "number", "severity": "minor",
                       "explanation": "numbers missing from the control table: " + ", ".join(unlisted[:8]),
                       "source_quote": None, "output_quote": None})
    return issues


def code_checks(body: str) -> list[dict]:
    """Checks that need no model (step 8)."""
    body = checked_text(body)
    issues = []
    for block in re.findall(r"```\s*\{?([a-z0-9_-]*)", body, re.I):
        if block.lower() != "mermaid":
            issues.append({"type": "code", "severity": "critical", "explanation": "code block in the page",
                           "source_quote": None, "output_quote": "```" + block})
    if re.search(r"^\s*(import |from \S+ import |def |class \w+[(:])", body, re.M):
        issues.append({"type": "code", "severity": "critical", "explanation": "a line of code in the text",
                       "source_quote": None, "output_quote": None})
    meta = re.findall(r"\b(?:the )?(?:instructor|speaker|lecturer|narrator)s?\b|\b(?:in|this|the|previous|next) "
                      r"(?:lesson|course|video|slide)s?\b|\b(?:the|this) notebook\b|\[[^\]]*\bS\d+\b[^\]]*\]|\bL\d{2}\b", body, re.I)
    if meta:
        issues.append({"type": "format", "severity": "critical",
                       "explanation": "the page refers to the teaching material or cites segments: "
                                      + ", ".join(sorted(set(m.lower() for m in meta)))[:200],
                       "source_quote": None, "output_quote": meta[0]})
    forward = re.findall(r"\bnext (?:step|lesson|video|film|section|chapter|module|part)\b|\byou will (?:now )?(?:use|learn|see|"
                         r"build|try|practi[cs]e)\b|\bin the next\b|\bcoming up\b|\blater (?:in this|we will|you will)\b|"
                         r"\bdeferred to\b", body, re.I)
    if forward:
        issues.append({"type": "format", "severity": "critical",
                       "explanation": "the page announces something outside itself: " + ", ".join(sorted(set(f.lower() for f in forward))),
                       "source_quote": None, "output_quote": forward[0]})
    unseen = re.findall(r"\b(?:tallest|shortest|highest|lowest) bars?\b|\b(?:the|this|that) (?:chart|figure|slide|graph|diagram)\b|"
                        r"\b(?:one|another|an earlier|a later) (?:version of the )?(?:plot|chart|figure)\b|\bon the (?:chart|plot|figure)\b",
                        body, re.I)
    if unseen:
        issues.append({"type": "format", "severity": "critical",
                       "explanation": "the page describes a figure the reader cannot see: " + ", ".join(sorted(set(u.lower() for u in unseen))),
                       "source_quote": None, "output_quote": unseen[0]})
    if re.search(r"^#\s", body, re.M) or re.search(r"^##\s*Sources\b", body, re.M | re.I):
        issues.append({"type": "format", "severity": "minor", "explanation": "title or Sources section written by the model",
                       "source_quote": None, "output_quote": None})
    if len(body.split()) < 150:
        issues.append({"type": "format", "severity": "critical", "explanation": "page shorter than 150 words",
                       "source_quote": None, "output_quote": None})
    return issues


def header_blocks(header: dict) -> str:
    """The real site's blocks: « In 30 seconds » and the key concept cards."""
    if not header:
        return ""
    bullets = "\n".join(f"- {b}" for b in header.get("in30", []))
    cards = "\n".join(f"::: {{.concept}}\n`{c['term']}`\n\n{c['definition']}\n:::" for c in header.get("concepts", []))
    return f"::: {{.in30}}\n{bullets}\n:::\n\n::: {{.concepts}}\n{cards}\n:::\n\n"


def sketch_block(sketch: dict | None) -> str:
    """The blackboard synthesis sketch (drawn in the browser by _includes/sketch.html)."""
    if not sketch or not sketch.get("items"):
        return ""
    import html as h
    import json
    spec = h.escape(json.dumps(sketch, ensure_ascii=False), quote=True)
    caption = h.escape(sketch.get("caption", ""))
    return (f'```{{=html}}\n<figure class="sketch-figure"><div class="sketch" data-spec="{spec}"></div>'
            f'<figcaption>{caption}</figcaption></figure>\n```\n\n')


def page_file(page: dict, body: str, units: list[dict], concepts: dict, section_path: str,
              header: dict | None = None, date: str | None = None, sketch: dict | None = None) -> str:
    sources, seen = [], set()
    for u in units:
        s = concepts[u["id"]]["source"]
        if s.get("url") in seen:
            continue
        seen.add(s.get("url"))
        sources.append({"label": label(s), "platform": s.get("platform"), "title": s.get("title"),
                        "course": s.get("course"), "lesson": s.get("lesson"), "url": s.get("url")})
    front = {"title": page["title"], **({"subtitle": header["subtitle"]} if header else {}),
             **({"date": date} if date else {}),
             "site-section": section_path,     # "section" is reserved by Quarto
             "kind": page.get("kind", "notion"),
             # traceability, kept here and not shown: each concept with its source and segments
             "concepts": [{"id": u["id"], "title": u["title"], "source": u["label"],
                           "segments": concepts[u["id"]]["source"].get("segments", [])} for u in units],
             "sources": sources}
    listing = sources_section(sources)
    return (f"---\n{yaml.safe_dump(front, sort_keys=False, allow_unicode=True, width=110)}---\n\n"
            f"{sketch_block(sketch)}{header_blocks(header)}{body.strip()}\n\n## Sources {{.sources}}\n\n{listing}\n")


def sources_section(sources: list[dict]) -> str:
    """Readable sources: a course with its lessons, an article or a video by its title."""
    courses, others = {}, []
    for s in sources:
        if s.get("course"):
            courses.setdefault((s["course"], s["platform"]), []).append(s)
        else:
            others.append(s)
    lines = []
    for (course, platform), lessons in courses.items():
        names = ", ".join(f"[{(l['lesson'] or '')[3:].replace('-', ' ').capitalize()}]({l['url']})" for l in lessons)
        lines.append(f"- *{course.replace('-', ' ').capitalize()}*, {platform} course: {names}")
    for s in others:
        title = re.split(r"\s+\|\s+", s.get("title") or "")[0]
        lines.append(f"- [{title}]({s['url']}), {s['platform']}")
    return "\n".join(lines)


def build_site(folder: Path, pages: list[dict], files: dict, sections: dict) -> tuple[bool, str]:
    """A small Quarto site with only the written pages, rendered to folder/site/_site."""
    site = folder / "site"
    if site.exists():
        shutil.rmtree(site)
    site.mkdir(parents=True)
    by_section: dict = {}
    for p in pages:
        if p["path"] in files:
            (site / p["path"]).parent.mkdir(parents=True, exist_ok=True)
            (site / p["path"]).write_text(files[p["path"]])
            by_section.setdefault(p["section"], []).append(p)
    sidebar = [{"section": sections[sid]["path"], "contents": [p["path"] for p in ps]}
               for sid, ps in by_section.items()]
    config = {"project": {"type": "website"},
              "website": {"title": "Carnet IA · test", "sidebar": {"style": "docked", "contents": ["index.qmd"] + sidebar}},
              "format": {"html": {"theme": "cosmo", "toc": True}}}
    (site / "_quarto.yml").write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
    index = ["---", "title: Carnet IA · pages written by the pipeline", "---", ""]
    for sid, ps in by_section.items():
        index += [f"## {sections[sid]['path']}", ""] + [f"- [{p['title']}]({p['path']})" for p in ps] + [""]
    (site / "index.qmd").write_text("\n".join(index))
    result = subprocess.run([str(QUARTO), "render", str(site)], capture_output=True, text=True)
    return result.returncode == 0, (result.stderr or result.stdout)[-2000:]
