"""Step 6 output: plan.yaml (to edit) and plan.md (one page to read).

Flags are computed by code, not by the model:
- question: the page fits no section of the taxonomy → Saloua assigns it or extends the taxonomy;
- small page (1-2 concepts), low confidence (< 0.7), conflict between sources;
- a source that alone fills many pages (> 5): a hint that its structure was copied (never a limit:
  every concept stays placed).
Pages with no flag are approved by default; flagged pages wait for Saloua.
"""
from __future__ import annotations

import re
from collections import Counter

SMALL_PAGE = 2
MANY_PAGES = 5
LOW_CONFIDENCE = 0.7


def label(source: dict) -> str:
    """Short name of a source for the plan: L06, YouTube, PRAGMA, NVIDIA…"""
    if source.get("label"):                                     # set in sources.yaml
        return source["label"]
    if source.get("type") == "deeplearning_ai":
        return "L" + (source.get("lesson") or "??")[:2]
    if source.get("type") == "youtube":
        return "YouTube"
    if "arxiv" in (source.get("platform") or ""):
        return (source.get("title") or "arXiv").split(":")[0].strip()[:20]
    host = (source.get("platform") or "web").split(".")
    name = host[-2] if len(host) >= 2 else host[0]
    return name.upper() if len(name) <= 6 else name.capitalize()


def make_plan(answer: dict, groups: list, concepts: list, sections: list, thread: str, unit_flags: list) -> dict:
    by_id = {c["id"]: c for c in concepts}
    group = {g["id"]: g for g in groups}
    section = {s["id"]: s for s in sections}
    placed, pages, skipped = set(), [], []
    for p in answer.get("pages", []):
        ids = [i for i in p.get("units", []) if i in group and i not in placed]
        placed.update(ids)
        if not ids:
            continue
        sec = section.get(p.get("section"))
        sources = Counter(label(by_id[m]["source"]) for i in ids for m in group[i]["members"])
        flags = []
        if not sec:
            q = p.get("question") or {}
            flags.append({"kind": "question", "best_existing": q.get("best_existing"),
                          "new_section": q.get("new_section"), "why": q.get("why")})
        size = sum(len(group[i]["members"]) for i in ids)
        if size <= SMALL_PAGE:
            flags.append({"kind": "small page", "detail": f"{size} concept(s)"})
        if (p.get("confidence") or 0) < LOW_CONFIDENCE and p.get("doubt"):     # only a named doubt is shown
            flags.append({"kind": "doubt", "detail": p["doubt"]})
        if p.get("conflict"):
            flags.append({"kind": "conflict", "detail": p["conflict"]})
        slug = re.sub(r"[^a-z0-9-]+", "-", (p.get("slug") or p.get("title", "page")).lower()).strip("-")
        pages.append({"title": p.get("title"), "kind": p.get("kind", "notion"),
                      "section": sec["id"] if sec else None,
                      "path": f"{sec['folder'] if sec else 'to-decide'}/{slug}.qmd",
                      "approved": not flags, "flags": flags, "confidence": p.get("confidence"), "doubt": p.get("doubt"),
                      "reason": p.get("reason"), "sources": dict(sources),
                      "concepts": [{"id": i, "title": group[i]["title"],
                                    "from": sorted({label(by_id[m]["source"]) for m in group[i]["members"]}),
                                    **({"merges": group[i]["members"]} if len(group[i]["members"]) > 1 else {})}
                                   for i in ids]})
    for s in answer.get("skip", []):
        if s.get("unit") in group and s["unit"] not in placed:
            placed.add(s["unit"])
            g = group[s["unit"]]
            skipped.append({"id": g["id"], "title": g["title"], "reason": s.get("reason"),
                            "from": sorted({label(by_id[m]["source"]) for m in g["members"]}), "approved": False})
    missing = [i for i in group if i not in placed]
    if missing:                                  # the model forgot some units: nothing is lost, they wait here
        pages.append({"title": "Not placed by the planner", "kind": "notion", "section": None,
                      "path": "to-decide/not-placed.qmd", "approved": False,
                      "flags": [{"kind": "question", "why": "the planner did not place these concepts"}],
                      "sources": {}, "concepts": [{"id": i, "title": group[i]["title"]} for i in missing]})
    order = {s["id"]: n for n, s in enumerate(sections)}
    for n, p in enumerate(pages):                     # reading order inside a section: the planner's order
        p["order"] = n + 1
    pages.sort(key=lambda p: (order.get(p["section"], 999), p["order"]))
    titles = Counter((p["title"] or "").lower() for p in pages)
    for p in pages:
        if titles[(p["title"] or "").lower()] > 1:
            p["flags"].append({"kind": "same title as another page", "detail": "merge them?"})
            p["approved"] = False
    studies = Counter(next(iter(p["sources"])) for p in pages if p["kind"] == "case-study" and len(p["sources"]) == 1)
    for p in pages:
        if p["kind"] == "case-study" and len(p["sources"]) == 1 and studies[next(iter(p["sources"]))] > 1:
            p["flags"].append({"kind": "several case studies for one source", "detail": next(iter(p["sources"]))})
            p["approved"] = False
    alone = Counter(next(iter(p["sources"])) for p in pages if len(p["sources"]) == 1)
    run_flags = [{"kind": "source fills many pages alone", "source": s, "pages": n,
                  "detail": "check that its own structure was not copied"} for s, n in alone.items() if n > MANY_PAGES]
    legend = {}
    for c in concepts:
        s = c["source"]
        legend.setdefault(label(s), f"{s.get('platform')} · {s.get('course') + ' · lesson ' + s.get('lesson') if s.get('course') else s.get('title')}")
    return {"run": thread, "legend": legend,
            "how_to": "Pages without flags are approved. For a flagged page: fix it (section, title, concepts) "
                      "and set approved: true, or leave it false to skip it. A skip is final only when approved. "
                      "`order` is the reading order inside a section: change it to move a page.",
            "run_flags": run_flags + unit_flags, "pages": pages, "skipped": skipped}


def render_md(plan: dict, sections: list, concepts_total: int, cost: float) -> str:
    sec = {s["id"]: s for s in sections}
    pages = plan["pages"]
    todo = [p for p in pages if not p["approved"]]
    questions = [p for p in pages if any(f["kind"] == "question" for f in p["flags"])]
    placed = sum(len(c.get("merges") or [c["id"]]) for p in pages for c in p["concepts"])
    skipped = sum(1 for s in plan["skipped"])
    out = [f"# Plan · {plan['run']}", "",
           f"**{len(pages)} pages** · {len(pages) - len(todo)} approved by default · **{len(todo)} to review** · "
           f"{placed} of {concepts_total} concepts placed, {skipped} skipped · "
           f"planning cost ${cost:.3f}", "",
           "Edit `plan.yaml` next to this file, then resume the run. ✓ approved · ⚠ to review · ❓ your decision", ""]
    if questions:
        out += ["## ❓ To decide: fits no section of the taxonomy", ""]
        for p in questions:
            q = next(f for f in p["flags"] if f["kind"] == "question")
            new = q.get("new_section") or {}
            out.append(f"- **{p['title']}** ({len(p['concepts'])} concepts · {' '.join(p['sources'])})  ")
            if q.get("best_existing") or new:
                out.append(f"  A) put it in {q.get('best_existing')} {sec.get(q.get('best_existing'), {}).get('path', '')}  ")
                out.append(f"  B) extend the taxonomy: {new.get('title')} under {new.get('parent')} ({new.get('scope')})  ")
            else:
                out.append("  " + ", ".join(c["title"] for c in p["concepts"]) + ": choose a page for it  ")
            if q.get("why"):
                out.append(f"  _{q['why']}_")
        out.append("")
    out += ["## Pages by section", ""]
    current = None
    for p in pages:
        if p["section"] != current:
            current = p["section"]
            out += ["", f"**{current} · {sec[current]['path']}**" if current else "**Not in the taxonomy**"]
        mark = "✓" if p["approved"] else ("❓" if any(f["kind"] == "question" for f in p["flags"]) else "⚠")
        notes = "; ".join(f["kind"] + (f": {f['detail']}" if f.get("detail") not in (None, "") and f["kind"] != "question"
                                       else "") for f in p["flags"])
        kind = "" if p["kind"] == "notion" else f" _({p['kind']})_"
        n = sum(len(c.get("merges") or [c["id"]]) for c in p["concepts"])
        out.append(f"- {mark} {p.get('order')}. {p['title']}{kind} · {n} concepts · {' '.join(p['sources'])}"
                   + (f" · ⚠ {notes}" if notes else ""))
    out += ["", f"## Skipped ({len(plan['skipped'])}): final only if you approve them in plan.yaml", ""]
    out += [f"- {s['title']} · {' '.join(s['from'])} · _{s['reason']}_" for s in plan["skipped"]]
    if plan["run_flags"]:
        out += ["", "## Other alerts", ""]
        out += [f"- {f['kind']}: " + ", ".join(f"{k} {v}" for k, v in f.items() if k != "kind") for f in plan["run_flags"]]
    by_source = Counter(s for p in pages for s in p["sources"])
    out += ["", "## Sources", ""]
    for name, n in by_source.most_common():
        full = plan.get("legend", {}).get(name, "")
        out.append(f"- **{name}** · {n} pages · {full}")
    return "\n".join(out) + "\n"
