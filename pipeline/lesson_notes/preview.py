"""A preview of the final site, with the real Carnet IA machinery: its theme, its Lua filter and its
pre-render script (reading times, « Lesson n of N », sidebar progress, home counts), its track pages
and listings. Built from the taxonomy and the pages written by the pipeline only (blank site, D19).
The real site is never modified: its files are read from origin/main with git.

python -m lesson_notes.preview --thread phase-a-7
"""
from __future__ import annotations

import argparse
import html
import re
import shutil
import subprocess
from pathlib import Path

import yaml

from .config import ROOT
from .writer import QUARTO

SKELETON = ["assets/theme.scss", "assets/theme-dark.scss", "assets/logo.svg", "_templates/path.ejs",
            "_templates/cards.ejs", "_includes/reading.html", "_filters/carnet.lua", "_scripts/notes_index.py"]
INCLUDES = ["sketch.html", "site-map.html"]
COLOURS = {"inside-models": ("t-llms", "$t-llms"), "ground-with-data": ("t-tools", "$t-tools"),
           "build-agents": ("t-agents", "$t-agents"), "measure": ("t-eval", "$t-eval"),
           "ship": ("t-guardrails", "$t-guardrails"), "toolbox": ("t-daily", "$t-daily")}


def git_file(site: Path, path: str) -> bytes:
    return subprocess.run(["git", "-C", str(site), "show", f"origin/main:{path}"], capture_output=True, check=True).stdout


def leaf_groups(track: dict) -> list[tuple[dict, dict | None]]:
    """The groups pages can sit in: a section without subsections, or each subsection (with its parent)."""
    out = []
    for s in track["sections"]:
        if s.get("subsections"):
            out += [(sub, s) for sub in s["subsections"]]
        else:
            out.append((s, None))
    return out


def topic_map(track_id: str) -> str:
    """The watercolour map of a topic page: one cloud per section, drawn from the notes index (site-map.html)."""
    return (f'```{{=html}}\n<section class="wmap-section"><div class="wmap" data-site-map="{track_id}" '
            f'data-root="../"></div></section>\n```')


HOME_MAP = """<section class="wmap-section" id="map" aria-labelledby="map-title">
  <div class="wmap-head"><h2 id="map-title">The map</h2><span>Every page of the notebook, from the model to the safeguards</span></div>
  <div class="wmap" data-site-map data-root=""></div>
</section>"""


def build_preview(out: Path, taxonomy: dict, pages: list[dict], files: dict, site_repo: Path,
                  home_sketch: dict | None = None, publish: bool = False, render: bool = True) -> tuple[bool, str]:
    """publish=True: the real site's title, address and wording (for the repository), no "preview"."""
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    tracks = taxonomy["tracks"]
    (out / "_includes").mkdir(parents=True, exist_ok=True)
    for include in INCLUDES:                                  # sketches in notes, watercolour maps on home and topic pages
        shutil.copy(Path(__file__).parent / "assets" / include, out / "_includes" / include)
    for path in SKELETON:
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        data = git_file(site_repo, path).decode()
        if path.endswith("notes_index.py"):                   # the real script, with our tracks
            data = re.sub(r'^TOPICS = \[.*?\]', "TOPICS = " + repr([t["id"] for t in tracks]), data, flags=re.M)
        if path.endswith("theme.scss"):                       # a coloured dot for each of our tracks
            data += "\n" + "\n".join(f'.navbar .nav-link[href*="{t["id"]}/"] {{ --dot: #{{{COLOURS.get(t["id"], ("", "$t-llms"))[1]}}}; }}'
                                     for t in tracks) + "\n"
        (out / path).write_text(data)

    by_group: dict = {}
    for n, p in enumerate(pages, 1):
        if p["path"] in files:
            (out / p["path"]).parent.mkdir(parents=True, exist_ok=True)
            text = files[p["path"]]
            track_id = p["path"].split("/")[0]
            head, _, body = text[3:].partition("\n---")
            meta = yaml.safe_load(head)
            meta.update(order=n, sidebar=track_id)
            (out / p["path"]).write_text("---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=110)
                                         + "---" + body)
            by_group.setdefault(p["section"], []).append(p)

    navbar, sidebars, steps = [], [], []
    for number, track in enumerate(tracks, 1):
        tid = track["id"]
        colour = COLOURS.get(tid, ("t-llms", ""))[0]
        navbar.append({"href": f"{tid}/index.qmd", "text": track["title"]})
        steps.append((number, track, colour))
        listings, body, side = [], [], [f"{tid}/index.qmd"]
        for group, parent in leaf_groups(track):
            folder = group["folder"][len(tid) + 1:]
            anchor = re.sub(r"[^a-z0-9]+", "-", folder).strip("-")
            ps = by_group.get(group["id"], [])
            title = f"{group['id']} {group['title']}"
            context = f"{parent['id']} {parent['title']} · " if parent else ""
            planned = "" if ps else " .planned"
            body.append(f"## {title} {{#track-{anchor} .group-title{planned} data-folder=\"{folder}\"}}\n\n"
                        f"::: {{.group-meta}}\n{context}{group.get('scope', '')}"
                        + ("" if ps else " · No page yet.") + "\n:::\n")
            if ps:
                lid = "l-" + anchor
                listings.append({"id": lid, "contents": f"{folder}/*.qmd", "template": "../_templates/path.ejs",
                                 "sort": "order", "fields": ["title", "subtitle", "image"]})
                body.append(f"::: {{#{lid}}}\n:::\n")
                side.append({"section": title, "contents": f"{group['folder']}/*.qmd"})
        sidebars.append({"id": tid, "title": track["title"], "style": "docked", "collapse-level": 1, "contents": side})
        front = {"title": track["title"], "body-classes": f"topic {colour} tracks", "path": "tracks", "toc": False,
                 "sidebar": False, "page-layout": "full", **({"listing": listings} if listings else {})}
        intro = track.get("note", "")
        (out / tid).mkdir(exist_ok=True)
        (out / tid / "index.qmd").write_text(
            "---\n" + yaml.safe_dump(front, sort_keys=False, allow_unicode=True) + "---\n\n"
            f"::: {{.topic-hero}}\n# {track['title']} {{.topic-h1}}\n\n{intro}\n\n"
            f"[]{{.topic-stats data-stat=\"topic\" data-topic=\"{tid}\"}}\n:::\n\n"
            f"{topic_map(tid)}\n\n" + "\n".join(body))

    path_html = "\n".join(
        f'<a class="lp-step {c}" href="{t["id"]}/index.html"><span class="lp-n">{n}</span>'
        f'<span class="lp-text"><span class="lp-name">{html.escape(t["title"])}</span>'
        f'<span class="lp-desc">{html.escape(", ".join(s["title"] for s in t["sections"][:3]))}</span></span>'
        f'<span class="lp-stat" data-stat="summary" data-topic="{t["id"]}"></span></a>'
        + ('<div class="lp-link" aria-hidden="true"></div>' if n < len(steps) else "")
        for n, t, c in steps)
    (out / "index.qmd").write_text(f"""---
pagetitle: "{"Carnet IA" if publish else "Carnet IA · preview"}"
body-classes: home
sidebar: false
toc: false
page-layout: full
---

```{{=html}}
<section class="home-hero">
  <div class="hero-text">
    <p class="hero-eyebrow">{"A technology watch on applied AI" if publish else "Preview · pages written by the pipeline on a blank site"}</p>
    <h1 class="hero-title">Understand the models.<br>Build with them.<br>Use them well.</h1>
    <p class="hero-lede">Key concepts of applied AI, synthesised from courses, papers and videos.</p>
    <div class="hero-actions"><a class="btn-dark" href="{tracks[0]['id']}/index.html">Start with “{tracks[0]['title']}” →</a></div>
  </div>
  <div class="learning-path" aria-labelledby="lp-label">
    <p class="lp-label" id="lp-label">The learning path</p>
    {path_html}
  </div>
</section>

{HOME_MAP}
```
""")
    config = yaml.safe_load(git_file(site_repo, "_quarto.yml"))
    config["project"] = {"type": "website", "output-dir": "_site", "pre-render": "_scripts/notes_index.py",
                         "render": ["*.qmd", "**/*.qmd", "!pipeline/", "!docs/"]}
    web = config["website"]
    web["description"] = "Key concepts of applied AI, synthesised from courses, papers and videos."
    if not publish:
        web["title"] = "Carnet IA · preview"
        web.pop("site-url", None)
    web["navbar"]["left"] = navbar
    web["sidebar"] = sidebars
    config["format"]["html"]["include-after-body"] = list(config["format"]["html"].get("include-after-body", [])) \
        + [f"_includes/{include}" for include in INCLUDES]
    (out / "_quarto.yml").write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
    if not render:
        return True, ""
    result = subprocess.run([str(QUARTO), "render", str(out)], capture_output=True, text=True)
    return result.returncode == 0, (result.stderr or result.stdout)[-2000:]


def main() -> None:
    parser = argparse.ArgumentParser(prog="lesson_notes.preview")
    parser.add_argument("--thread", required=True)
    args = parser.parse_args()
    run = ROOT / "output" / "runs" / args.thread
    sources = yaml.safe_load((ROOT / "sources.yaml").read_text())
    taxonomy = yaml.safe_load((ROOT / sources["site"]["taxonomy"]).read_text())
    plan = yaml.safe_load((run / "plan.yaml").read_text())
    files = {p["path"]: (run / "site" / p["path"]).read_text() for p in plan["pages"] if (run / "site" / p["path"]).exists()}
    ok, log = build_preview(run / "preview", taxonomy, plan["pages"], files, (ROOT / sources["site"]["path"]).resolve())
    print("OK" if ok else log)
    print(run / "preview" / "_site" / "index.html")


if __name__ == "__main__":
    main()
