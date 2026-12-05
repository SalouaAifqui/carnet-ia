"""The pipeline as a LangGraph graph.

START → load_sources → Send (one per unit) → unit subgraph → fusion
      → build_site_index → cluster_concepts → route_concepts (plan, then reading order per section)
      → review_plan (interrupt 1: plan.yaml) → write_pages ⇄ check_pages → render_site
      → review_diff (interrupt 2: approve → END, reject with comments → write_pages)
unit subgraph: [cached?] read ⇄ judge_notes → extract ⇄ judge_concepts → finish   (⇄ = one correction at most)
A unit whose source, prompts and models have not changed is not recomputed (pipeline/cache.json).

python -m lesson_notes.graph --sources sources.yaml --check            (free: are the sources readable?)
python -m lesson_notes.graph --sources sources.yaml --thread phase-a-1 [--only nvidia]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import operator
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Annotated, TypedDict

import yaml
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from . import config as cfg
from .adapters import ADAPTERS, detect_type
from .judges import critical, found, issues_block, normalise, ocr_text, parse_json, verify
from .llm import call, call_batch, call_batch_many, cost, key, parts_from_source
from . import prompts
from .prompts import FIGURE_SKETCH, JUDGE_PAGE, ORDER_PAGES, PAGE_HEADER, SKETCH
from .prompts import CLUSTER_CONCEPTS, EXTRACT_CONCEPTS, FIX, JUDGE, PLAN_PAGES, READ_LESSON, SECOND_PASS, WRITE_PAGE
from .writer import (build_site, checked_text, code_checks, figure_requests, link_checks, number_checks, page_file,
                     page_units, publish_body, reader_text, section_outline, units_text, writer_input)
from .plan import label, make_plan, render_md
from .preview import build_preview
from .site_index import build_index

CONFIG = cfg.load()
OUTPUT = cfg.ROOT / CONFIG["output_dir"]


class UnitState(TypedDict, total=False):
    unit: dict
    notes: str
    notes_v1: str
    notes_tries: int
    notes_issues: list
    notes_issues_v1: list
    concepts: list
    concepts_raw: str
    concepts_v1: list
    concepts_tries: int
    concept_issues: list
    concept_issues_v1: list
    report: dict
    flags: Annotated[list, operator.add]
    costs: Annotated[list, operator.add]


class RunState(TypedDict, total=False):
    sources_file: str
    only: str
    thread: str
    units: list
    site_index: dict
    groups: list
    plan: dict
    plan_file: str
    drafts: dict
    drafts_v1: dict
    page_issues: dict
    page_issues_v1: dict
    write_tries: int
    report: dict
    review: dict
    last_written: list
    concepts: Annotated[list, operator.add]
    flags: Annotated[list, operator.add]
    costs: Annotated[list, operator.add]
    summary: dict


# ---------------------------------------------------------------- helpers

def llm(node: str, unit: dict, content: list, system: str) -> tuple[str, dict]:
    provider, model, *options = CONFIG["nodes"][node]
    effort = options[0] if options else None
    if "batch" in options[1:]:
        text, usage = call_batch(model, key(provider), content, system, effort)
    else:
        text, usage = call(provider, model, key(provider), content, system, effort)
    now = datetime.now().astimezone()
    return text, {"node": node, "unit": unit["key"], "provider": provider, "model": model,
                  "tokens_in": usage.get("prompt_tokens", usage.get("input_tokens", 0)),
                  "tokens_out": usage.get("completion_tokens", usage.get("output_tokens", 0)),
                  "cost_usd": cost(provider, model, usage, CONFIG["prices"], now) or 0.0,
                  "at": now.isoformat(timespec="seconds")}


def save(unit: dict, name: str, data) -> None:
    folder = Path(unit["folder"]) / "pipeline"
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False))


def flag(unit: dict, node: str, kind: str, detail) -> dict:
    return {"unit": unit["key"], "node": node, "kind": kind, "detail": detail}


def source_corpus(unit: dict) -> str:
    data = json.loads((Path(unit["folder"]) / "source.json").read_text())
    return normalise(" ".join(s["text"] for s in data["segments"]) + " " + ocr_text(Path(unit["folder"])))


def judge(node: str, unit: dict, source: list, output: str, previous: list | None,
          source_text: str, output_text: str, system: str = JUDGE) -> tuple[list, list, dict]:
    """(kept issues, discarded issues, cost). Second pass: only the previous issues are re-checked.
    Notes and concepts use JUDGE (strict: nothing may be lost); pages use JUDGE_PAGE."""
    content = [("text", "SOURCE:")] + source + [("text", "OUTPUT:\n" + output)]
    if previous:
        content.append(("text", SECOND_PASS + issues_block(previous)))
    text, spent = llm(node, unit, content, system)
    try:
        issues = parse_json(text).get("issues", [])
    except (ValueError, AttributeError):
        issues = []
    kept, discarded = verify(issues, source_text, output_text)
    return kept, discarded, spent


# ---------------------------------------------------------------- unit subgraph

def notes_key(unit: dict) -> str:
    """The notes only depend on the source, the reading and judging prompts and their models."""
    parts = [(Path(unit["folder"]) / "source.json").read_bytes()]
    parts += [getattr(prompts, n).encode() for n in ("READ_LESSON", "JUDGE", "SECOND_PASS", "FIX")]
    parts += [json.dumps({n: CONFIG["nodes"][n] for n in ("read_lesson", "judge_notes")}).encode()]
    return hashlib.sha256(b"\0".join(parts)).hexdigest()


def knowledge(notes: str) -> str:
    """The notes without their « Unclear or incomplete » section: it is there for review, it is not
    knowledge, so concepts are never made from it (decision D23)."""
    return re.split(r"^##\s*Unclear", notes, maxsplit=1, flags=re.M | re.I)[0].rstrip()


def cache_key(unit: dict) -> str:
    """Same source, same prompts, same models → same result."""
    parts = [(Path(unit["folder"]) / "source.json").read_bytes()]
    parts += [getattr(prompts, n).encode() for n in ("READ_LESSON", "EXTRACT_CONCEPTS", "JUDGE", "SECOND_PASS", "FIX")]
    parts += [json.dumps({n: CONFIG["nodes"][n] for n in ("read_lesson", "judge_notes", "extract_concepts",
                                                          "judge_concepts")}).encode()]
    return hashlib.sha256(b"\0".join(parts)).hexdigest()


def cached(state: UnitState) -> dict:
    unit = state["unit"]
    path = Path(unit["folder"]) / "pipeline" / "cache.json"
    if path.exists():
        data = json.loads(path.read_text())
        if data.get("key") == cache_key(unit):
            return {"concepts": data["concepts"], "flags": data["flags"], "report": {**data["report"], "cached": True}}
    notes = Path(unit["folder"]) / "pipeline" / "notes_cache.json"
    if notes.exists():                                  # notes still valid: only the concepts are redone
        data = json.loads(notes.read_text())
        if data.get("key") == notes_key(unit):
            return {"notes": data["notes"], "notes_tries": data["notes_tries"], "notes_issues": data["notes_issues"],
                    "notes_issues_v1": data.get("notes_issues_v1", []), "report": {"notes_cached": True}}
    return {}


def after_cache(state: UnitState) -> str:
    report = state.get("report", {})
    return END if report.get("cached") else ("extract" if report.get("notes_cached") else "read")


def read(state: UnitState) -> dict:
    unit, tries = state["unit"], state.get("notes_tries", 0)
    content = parts_from_source(Path(unit["folder"]), CONFIG["image_max_width"])
    if tries:                                                   # the one correction
        content += [("text", "YOUR PREVIOUS OUTPUT:\n" + state["notes"]),
                    ("text", FIX + issues_block(critical(state["notes_issues"])))]
    try:
        notes, spent = llm("read_lesson", unit, content, READ_LESSON)
    except RuntimeError as error:
        return {"notes": state.get("notes", ""), "notes_tries": 2, "notes_issues": [],
                "flags": [flag(unit, "read_lesson", "failed", str(error))]}
    save(unit, f"notes.v{tries + 1}.md", notes)
    return {"notes": notes, "notes_tries": tries + 1, "costs": [spent],
            **({"notes_v1": notes} if not tries else {})}


def judge_notes(state: UnitState) -> dict:
    unit, tries = state["unit"], state.get("notes_tries", 0)
    if not state.get("notes"):
        return {"notes_issues": []}
    source = parts_from_source(Path(unit["folder"]), CONFIG["image_max_width"])
    previous = critical(state.get("notes_issues", [])) if tries == 2 else None
    try:
        kept, discarded, spent = judge("judge_notes", unit, source, state["notes"], previous,
                                       source_corpus(unit), normalise(state["notes"]))
    except RuntimeError as error:
        return {"notes_issues": [], "flags": [flag(unit, "judge_notes", "failed", str(error))]}
    save(unit, f"judge_notes.v{tries}.json", {"kept": kept, "discarded": discarded})
    out = {"notes_issues": kept, "costs": [spent]}
    if tries == 1:
        out["notes_issues_v1"] = kept
    elif tries == 2 and len(critical(kept)) > len(critical(state.get("notes_issues_v1", []))):
        out.update(notes=state["notes_v1"], notes_issues=state["notes_issues_v1"])   # keep the better version
    return out


def after_notes(state: UnitState) -> str:
    if critical(state.get("notes_issues", [])) and state.get("notes_tries", 0) < 2:
        return "read"
    return "extract"


def extract(state: UnitState) -> dict:
    unit, tries = state["unit"], state.get("concepts_tries", 0)
    meta = unit["meta"]
    if not tries and state.get("notes"):                # the notes are final: keep them for later runs
        save(unit, "notes_cache.json", {"key": notes_key(unit), "notes": state["notes"],
                                        "notes_tries": state.get("notes_tries"),
                                        "notes_issues": state.get("notes_issues", []),
                                        "notes_issues_v1": state.get("notes_issues_v1", [])})
    content = [("text", f"Source: {meta['title']} ({meta['platform']})" +
                (f", course {meta['course']}, lesson {meta['lesson']}" if meta.get("course") else "") +
                "\n\nNOTES:\n" + knowledge(state.get("notes", "")))]
    if tries:
        content += [("text", "YOUR PREVIOUS OUTPUT:\n" + state.get("concepts_raw", "")),
                    ("text", FIX + issues_block(critical(state["concept_issues"])))]
    try:
        raw, spent = llm("extract_concepts", unit, content, EXTRACT_CONCEPTS)
    except RuntimeError as error:
        return {"concepts": [], "concepts_tries": 2, "concept_issues": [],
                "flags": [flag(unit, "extract_concepts", "failed", str(error))]}
    try:
        concepts = parse_json(raw)
        assert isinstance(concepts, list)
    except (ValueError, AssertionError):
        concepts = []
    for n, c in enumerate(concepts, 1):                         # ids and sources set by code, not by the model
        c["id"] = f"{unit['key'].replace('/', '-')}-{n}"
        c["source"] = {**{k: meta.get(k) for k in ("type", "platform", "title", "url", "course", "lesson", "label")},
                       "segments": (c.get("source") or {}).get("segments", [])}
    save(unit, f"concepts.v{tries + 1}.json", concepts)
    return {"concepts": concepts, "concepts_raw": raw, "concepts_tries": tries + 1, "costs": [spent],
            **({"concepts_v1": concepts} if not tries else {})}


def judge_concepts(state: UnitState) -> dict:
    unit, tries = state["unit"], state.get("concepts_tries", 0)
    if not state.get("concepts"):
        issue = {"type": "format", "severity": "critical", "explanation": "no valid JSON list of concepts",
                 "source_quote": None, "output_quote": None}
        return {"concept_issues": [issue], **({"concept_issues_v1": [issue]} if tries == 1 else {})}
    output = json.dumps(state["concepts"], indent=1, ensure_ascii=False)
    previous = critical(state.get("concept_issues", [])) if tries == 2 else None
    try:
        notes = knowledge(state["notes"])
        kept, discarded, spent = judge("judge_concepts", unit, [("text", notes)], output, previous,
                                       normalise(notes), normalise(output))
    except RuntimeError as error:
        return {"concept_issues": [], "flags": [flag(unit, "judge_concepts", "failed", str(error))]}
    save(unit, f"judge_concepts.v{tries}.json", {"kept": kept, "discarded": discarded})
    out = {"concept_issues": kept, "costs": [spent]}
    if tries == 1:
        out["concept_issues_v1"] = kept
    elif tries == 2 and len(critical(kept)) > len(critical(state.get("concept_issues_v1", []))):
        out.update(concepts=state["concepts_v1"], concept_issues=state["concept_issues_v1"])
    return out


def after_concepts(state: UnitState) -> str:
    if critical(state.get("concept_issues", [])) and state.get("concepts_tries", 0) < 2:
        return "extract"
    return "finish"


def finish(state: UnitState) -> dict:
    unit = state["unit"]
    flags = []
    for node, issues in (("judge_notes", state.get("notes_issues", [])),
                         ("judge_concepts", state.get("concept_issues", []))):
        if critical(issues):
            flags.append(flag(unit, node, "unresolved after one correction", critical(issues)))
    save(unit, "notes.md", state.get("notes", ""))
    save(unit, "concepts.json", state.get("concepts", []))
    report = {"unit": unit["key"], "notes_tries": state.get("notes_tries"),
              "concepts_tries": state.get("concepts_tries"), "concepts": len(state.get("concepts", [])),
              "notes_critical_v1": len(critical(state.get("notes_issues_v1", []))),
              "notes_critical_final": len(critical(state.get("notes_issues", []))),
              "concepts_critical_v1": len(critical(state.get("concept_issues_v1", []))),
              "concepts_critical_final": len(critical(state.get("concept_issues", [])))}
    save(unit, "report.json", report)
    save(unit, "cache.json", {"key": cache_key(unit), "concepts": state.get("concepts", []), "flags": flags,
                              "report": report})
    return {"flags": flags, "report": report}


def unit_graph():
    g = StateGraph(UnitState)
    for name, fn in (("cached", cached), ("read", read), ("judge_notes", judge_notes), ("extract", extract),
                     ("judge_concepts", judge_concepts), ("finish", finish)):
        g.add_node(name, fn)
    g.add_edge(START, "cached")
    g.add_conditional_edges("cached", after_cache, ["read", "extract", END])
    g.add_edge("read", "judge_notes")
    g.add_conditional_edges("judge_notes", after_notes, ["read", "extract"])
    g.add_edge("extract", "judge_concepts")
    g.add_conditional_edges("judge_concepts", after_concepts, ["extract", "finish"])
    g.add_edge("finish", END)
    return g.compile()


# ---------------------------------------------------------------- main graph

def source_words(unit: dict) -> int:
    data = json.loads((Path(unit["folder"]) / "source.json").read_text())
    return sum(len(s["text"].split()) for s in data["segments"])


def load_sources(state: RunState) -> dict:
    """Step 1 for every source (skipped when sources.yaml has not changed since the last ingestion).
    A source that fails, or that gives almost no text, is left out with an alert in the plan: the
    other sources go on."""
    path = Path(state["sources_file"])
    entries = yaml.safe_load(path.read_text())["sources"]          # only the sources count, not the site settings
    stamp = hashlib.sha256(json.dumps([{k: v for k, v in e.items() if k not in ("label", "publisher")} for e in entries],
                                      sort_keys=True).encode()).hexdigest()
    labels = {e["url"]: e["label"] for e in entries if e.get("label")}
    done = OUTPUT / "ingestion.json"
    previous = json.loads(done.read_text()) if done.exists() else {}
    flags = []
    if isinstance(previous, dict) and previous.get("stamp") == stamp:
        units = previous["units"]
    else:
        units = []
        for entry in entries:
            kind = entry.get("type") or detect_type(entry["url"])
            print(f"Source: {entry['url']} ({kind})")
            try:
                got = ADAPTERS[kind](entry, CONFIG)
            except Exception as error:                  # one source failing never stops the others
                got = []
                flags.append({"unit": entry["url"], "node": "load_sources", "kind": "source failed",
                              "detail": f"{type(error).__name__}: {str(error)[:300]}"})
                print(f"  ✗ {flags[-1]['detail']}")
            if not got and not any(f["unit"] == entry["url"] for f in flags):
                flags.append({"unit": entry["url"], "node": "load_sources", "kind": "source failed",
                              "detail": "no usable content (no video lesson, nothing extracted)"})
            units += got
        if not flags:                                   # a failed source is tried again next time
            done.write_text(json.dumps({"stamp": stamp, "units": units}, indent=2, ensure_ascii=False))
    kept = []
    for u in units:
        if state.get("only") and state["only"] not in u["folder"]:
            continue
        words = source_words(u)
        if words < CONFIG["min_source_words"]:
            flags.append({"unit": u["meta"]["url"], "node": "load_sources", "kind": "source too short",
                          "detail": f"{words} words: blocked page, paywall, page built in JavaScript or video "
                                    "without speech? Left out."})
            continue
        kept.append({"key": str(Path(u["folder"]).relative_to(OUTPUT)), "folder": u["folder"],
                     "meta": {**u["meta"], **({"label": labels[u["meta"]["url"]]} if u["meta"]["url"] in labels else {})}})
    if not kept:
        raise SystemExit("No usable source. " + "; ".join(f"{f['unit']}: {f['detail']}" for f in flags))
    return {"units": kept, "flags": flags}


def check_sources(sources_file: str, only: str = "") -> None:
    """--check: step 1 only, free (no model is called). One line per source, then the alerts."""
    try:
        out = load_sources({"sources_file": sources_file, "only": only})
    except SystemExit as stop:
        out = {"units": [], "flags": []}
        print(stop)
    print(f"\n{'source':58} {'type':16} {'segments':>8} {'words':>7} {'images':>6}")
    for u in out["units"]:
        data = json.loads((Path(u["folder"]) / "source.json").read_text())
        title = (u["meta"].get("label") or u["meta"].get("lesson") or u["meta"]["title"])[:56]
        print(f"{title:58} {u['meta']['type']:16} {len(data['segments']):>8} {source_words(u):>7} "
              f"{sum(len(s['images']) for s in data['segments']):>6}")
    for f in out["flags"]:
        print(f"⚠ {f['kind']}: {f['unit']}\n  {f['detail']}")
    print(f"\n{len(out['units'])} source(s) ready, {len(out['flags'])} alert(s). Nothing was paid.")


def fan_out(state: RunState) -> list[Send]:
    return [Send("unit", {"unit": u}) for u in state["units"]]


def fusion(state: RunState) -> dict:
    folder = OUTPUT / "runs" / state["thread"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "concepts.json").write_text(json.dumps(state.get("concepts", []), indent=2, ensure_ascii=False))
    (folder / "flags.json").write_text(json.dumps(state.get("flags", []), indent=2, ensure_ascii=False))
    (folder / "costs.json").write_text(json.dumps(state.get("costs", []), indent=2))
    by_node: dict = {}
    for c in state.get("costs", []):
        n = by_node.setdefault(c["node"], {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0})
        n["calls"] += 1
        n["tokens_in"] += c["tokens_in"]
        n["tokens_out"] += c["tokens_out"]
        n["cost_usd"] = round(n["cost_usd"] + c["cost_usd"], 4)
    summary = {"thread": state["thread"], "units": len(state["units"]), "concepts": len(state.get("concepts", [])),
               "flags": len(state.get("flags", [])), "by_node": by_node,
               "total_usd": round(sum(c["cost_usd"] for c in state.get("costs", [])), 4)}
    (folder / "summary.json").write_text(json.dumps(summary, indent=2))
    return {"summary": summary}


def run_llm(node: str, content: list, system: str) -> tuple[dict, dict]:
    text, spent = llm(node, {"key": "run"}, content, system)
    return parse_json(text), spent


def build_site_index(state: RunState) -> dict:
    sources_file = Path(state["sources_file"])
    site = yaml.safe_load(sources_file.read_text())["site"]
    return {"site_index": build_index(site, sources_file.parent)}


def cluster_concepts(state: RunState) -> dict:
    """Step 5: the same concept from several sources becomes one group (one LLM call for the batch)."""
    concepts = state.get("concepts", [])
    listing = [{"id": c["id"], "title": c.get("title"), "summary": c.get("summary"),
                "source": c["source"].get("course") or c["source"].get("title")} for c in concepts]
    answer, spent = run_llm("cluster_concepts", [("text", json.dumps(listing, ensure_ascii=False))], CLUSTER_CONCEPTS)
    ids, seen, groups = {c["id"] for c in concepts}, set(), []
    for g in answer.get("groups", []):
        members = [m for m in g.get("members", []) if m in ids and m not in seen]
        if len(members) >= 2:
            seen.update(members)
            groups.append({"id": f"G{len(groups) + 1}", "title": g.get("title"), "members": members,
                           "reason": g.get("reason")})
    groups += [{"id": c["id"], "title": c.get("title"), "members": [c["id"]], "reason": None}
               for c in concepts if c["id"] not in seen]
    return {"groups": groups, "costs": [spent]}


def publishers(sources_file: str):
    """who(source) → the `publisher` that sources.yaml gives for that source, or None. A course entry
    covers all its lessons (matched on the course name in its URL). Read at writing time, so the
    cached notes and concepts stay valid."""
    entries = yaml.safe_load(Path(sources_file).read_text())["sources"]

    def who(source: dict):
        for e in entries:
            if e.get("publisher") and (e["url"] == source.get("url") or
                                       (source.get("course") and f"/courses/{source['course']}/" in e["url"])):
                return e["publisher"]
        return None
    return who


def order_pages(plan: dict) -> tuple[dict, dict | None]:
    """Reading order inside each section (one small call): a page comes after the pages whose
    concepts it needs. The planner's order is kept where the model gives nothing usable."""
    by_section: dict = {}
    for p in plan["pages"]:
        if p.get("section"):
            by_section.setdefault(p["section"], []).append(p)
    asked = {s: [{"path": p["path"], "title": p["title"], "kind": p.get("kind"),
                  "concepts": [c.get("title") for c in p["concepts"]]} for p in ps]
             for s, ps in by_section.items() if len(ps) > 1}
    spent = None
    answer = {}
    if asked:
        try:
            answer, spent = run_llm("order_pages", [("text", json.dumps(asked, ensure_ascii=False))], ORDER_PAGES)
        except (RuntimeError, ValueError):
            answer = {}
    for section, ps in by_section.items():
        paths = [q for q in (answer.get(section) or []) if isinstance(q, str)] if isinstance(answer, dict) else []
        rank = {path: n for n, path in enumerate(dict.fromkeys(paths))}
        ps.sort(key=lambda p: (rank.get(p["path"], len(rank)), p["order"]))     # unknown pages keep their place, last
        for n, p in enumerate(ps, 1):
            p["order"] = n
    sections = list(dict.fromkeys(p.get("section") for p in plan["pages"]))
    plan["pages"].sort(key=lambda p: (sections.index(p.get("section")), p["order"]))
    return plan, spent


def route_concepts(state: RunState) -> dict:
    """Step 6: groups → pages in the taxonomy's sections (batch planning on a blank site, D16)
    → plan.yaml (to edit) and plan.md (to read)."""
    by_id = {c["id"]: c for c in state.get("concepts", [])}
    units = [{"id": g["id"], "title": g["title"], "type": by_id[g["members"][0]].get("type"),
              "summary": " / ".join(by_id[m].get("summary", "") for m in g["members"]),
              "sources": sorted({label(by_id[m]["source"]) for m in g["members"]})} for g in state["groups"]]
    sections = state["site_index"]["sections"]
    content = [("text", "SECTIONS:\n" + json.dumps([{k: s[k] for k in ("id", "path", "scope")} for s in sections],
                                                   ensure_ascii=False)),
               ("text", "EXISTING PAGES:\n" + json.dumps(state["site_index"]["pages"], ensure_ascii=False)),
               ("text", "UNITS:\n" + json.dumps(units, ensure_ascii=False))]
    answer, spent = run_llm("route_concepts", content, PLAN_PAGES)
    plan = make_plan(answer, state["groups"], state.get("concepts", []), sections, state["thread"],
                     [{"unit": f["unit"], "kind": f["kind"], "detail": f["detail"]} for f in state.get("flags", [])])
    plan, order_spent = order_pages(plan)
    folder = OUTPUT / "runs" / state["thread"]
    (folder / "plan.yaml").write_text(yaml.safe_dump(plan, sort_keys=False, allow_unicode=True, width=110))
    planning_cost = sum(c["cost_usd"] for c in state.get("costs", []) if c["node"] in ("cluster_concepts",)) \
        + spent["cost_usd"] + (order_spent["cost_usd"] if order_spent else 0)
    (folder / "plan.md").write_text(render_md(plan, sections, len(state.get("concepts", [])), planning_cost))
    return {"plan": plan, "plan_file": str(folder / "plan.yaml"), "costs": [spent] + ([order_spent] if order_spent else [])}


def review_plan(state: RunState) -> dict:
    """First interrupt: Saloua reads plan.yaml, edits it, then resumes the run."""
    interrupt({"plan_md": state["plan_file"].replace(".yaml", ".md"), "pages": len(state["plan"]["pages"]),
               "to_review": sum(not p["approved"] for p in state["plan"]["pages"])})
    return {"plan": yaml.safe_load(Path(state["plan_file"]).read_text())}


def write_pages(state: RunState) -> dict:
    """Step 7: one request per approved page, all in one batch (Sonnet, half price). On the second
    pass, only the pages with critical issues are rewritten, with their issues."""
    tries = state.get("write_tries", 0)
    review = state.get("review") or {}
    concepts = {c["id"]: c for c in state.get("concepts", [])}
    sections = {s["id"]: s for s in state["site_index"]["sections"]}
    pages = [p for p in state["plan"]["pages"] if p.get("approved") and p.get("section") in sections]
    wanted = set(review.get("pages") or [p["path"] for p in pages]) if review else None
    requests = {}
    who = publishers(state["sources_file"])
    written = set(state.get("last_written") or [p["path"] for p in pages])
    for n, page in enumerate(pages):
        if tries and (page["path"] not in written or not critical(state["page_issues"].get(page["path"], []))):
            continue                                 # a correction only for the pages written in this round
        if wanted is not None and not tries and page["path"] not in wanted:
            continue
        units = page_units(page, concepts, who)
        content = [("text", writer_input(page, units, sections[page["section"]]["path"],
                                         section_outline(page, pages)))]
        if tries:
            content += [("text", "YOUR PREVIOUS OUTPUT:\n" + state["drafts"][page["path"]]),
                        ("text", FIX + issues_block(critical(state["page_issues"][page["path"]])))]
        elif review.get("comments"):
            content += [("text", "COMMENTS OF THE SITE OWNER ON THE PREVIOUS VERSION (apply them):\n"
                         + review["comments"])]
        requests[f"p{n}"] = content
    provider, model, *options = CONFIG["nodes"]["write_pages"]
    results = call_batch_many(model, key(provider), requests, WRITE_PAGE, options[0] if options else None)
    drafts, costs, flags = dict(state.get("drafts", {})), [], []
    now = datetime.now().astimezone()
    for n, page in enumerate(pages):
        result = results.get(f"p{n}")
        if result is None:
            continue
        if isinstance(result, Exception):
            flags.append({"unit": page["path"], "node": "write_pages", "kind": "failed", "detail": str(result)})
            continue
        text, usage = result
        drafts[page["path"]] = text
        costs.append({"node": "write_pages", "unit": page["path"], "provider": provider, "model": model,
                      "tokens_in": usage.get("input_tokens", 0), "tokens_out": usage.get("output_tokens", 0),
                      "cost_usd": cost(provider, model, usage, CONFIG["prices"], now) or 0.0,
                      "at": now.isoformat(timespec="seconds")})
    out = {"drafts": drafts, "write_tries": tries + 1, "costs": costs, "flags": flags}
    if not tries:
        out["drafts_v1"] = drafts
        out["last_written"] = [pages[int(cid[1:])]["path"] for cid in results]
    return out


def check_pages(state: RunState) -> dict:
    """Step 8: code checks, then a judge from another provider (quotes verified). Second pass:
    only the rewritten pages, only their previous issues; the better version is kept."""
    from concurrent.futures import ThreadPoolExecutor
    tries = state["write_tries"]
    concepts = {c["id"]: c for c in state.get("concepts", [])}
    pages = {p["path"]: p for p in state["plan"]["pages"] if p["path"] in state["drafts"]}
    previous = state.get("page_issues", {})
    written = set(state.get("last_written") or pages)
    todo = [path for path in pages if path in written and (tries == 1 or critical(previous.get(path, [])))]
    who = publishers(state["sources_file"])
    approved = [p for p in state["plan"]["pages"] if p.get("approved") and p.get("section")]

    def one(path):
        units = page_units(pages[path], concepts, who)
        body = state["drafts"][path]
        source = units_text(units)
        outline = {q["file"] for q in section_outline(pages[path], approved) if not q["current"]}
        issues = code_checks(body) + link_checks(checked_text(body), outline) + number_checks(body, source)
        read = reader_text(body)                                   # the judge reads the page as a reader would
        try:
            kept, discarded, spent = judge("check_pages", {"key": path}, [("text", source)], read,
                                           critical(previous.get(path, [])) if tries == 2 else None,
                                           normalise(source), normalise(read), JUDGE_PAGE)
        except RuntimeError as error:
            return path, issues, [], None, str(error)
        return path, issues + kept, discarded, spent, None

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(one, todo))
    issues, costs, flags, drafts = dict(previous), [], [], dict(state["drafts"])
    for path, found_issues, discarded, spent, error in results:
        if error:
            flags.append({"unit": path, "node": "check_pages", "kind": "failed", "detail": error})
        if spent:
            costs.append(spent)
        if tries == 2 and len(critical(found_issues)) > len(critical(state.get("page_issues_v1", {}).get(path, []))):
            drafts[path] = state["drafts_v1"][path]               # the rewrite is worse: keep the first version
            found_issues = state["page_issues_v1"][path]
        issues[path] = found_issues
        save({"folder": str(OUTPUT / "runs" / state["thread"])}, f"check_{Path(path).stem}.v{tries}.json",
             {"kept": found_issues, "discarded": discarded})
    out = {"page_issues": issues, "costs": costs, "flags": flags, "drafts": drafts}
    if tries == 1:
        out["page_issues_v1"] = issues
    return out


def after_check(state: RunState) -> str:
    written = set(state.get("last_written") or state["page_issues"])
    if state["write_tries"] < 2 and any(critical(i) for p, i in state["page_issues"].items() if p in written):
        return "write_pages"
    return "render_site"


def page_headers(folder: Path, pages: list, drafts: dict) -> tuple[dict, list]:
    """Subtitle, « In 30 seconds » and key concepts of each page (Haiku), cached by page text."""
    from concurrent.futures import ThreadPoolExecutor
    cache_path = folder / "headers.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    todo = [p for p in pages if hashlib.sha256(drafts[p["path"]].encode()).hexdigest() not in cache]

    def one(page):
        text, spent = llm("page_header", {"key": page["path"]},
                          [("text", f"PAGE: {page['title']}\n\n{drafts[page['path']]}")], PAGE_HEADER)
        return page, parse_json(text), spent
    costs = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for page, header, spent in pool.map(one, todo):
            cache[hashlib.sha256(drafts[page["path"]].encode()).hexdigest()] = header
            costs.append(spent)
    cache_path.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    return {p["path"]: cache.get(hashlib.sha256(drafts[p["path"]].encode()).hexdigest()) for p in pages}, costs


def page_sketches(folder: Path, pages: list, drafts: dict, headers: dict, only: set | None = None) -> tuple[dict, list]:
    """The blackboard sketch of each page (Sonnet, one batch), cached by page text. `only`: draw
    new sketches for these pages only (the others keep theirs, or none)."""
    cache_path = folder / "sketches.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    digest = {p["path"]: hashlib.sha256(drafts[p["path"]].encode()).hexdigest() for p in pages}
    requests = {}
    for n, p in enumerate(pages):
        if digest[p["path"]] not in cache and (only is None or p["path"] in only):
            head = headers.get(p["path"]) or {}
            requests[f"s{n}"] = [("text", f"PAGE: {p['title']}\n\nIN 30 SECONDS:\n" + "\n".join(head.get("in30", []))
                                  + "\n\nTEXT:\n" + drafts[p["path"]])]
    costs = []
    if requests:
        provider, model, *options = CONFIG["nodes"]["page_sketch"]
        results = call_batch_many(model, key(provider), requests, SKETCH, options[0] if options else None)
        now = datetime.now().astimezone()
        for cid, result in results.items():
            if isinstance(result, Exception):
                continue
            text, usage = result
            p = pages[int(cid[1:])]
            try:
                cache[digest[p["path"]]] = parse_json(text)
            except ValueError:
                continue
            costs.append({"node": "page_sketch", "unit": p["path"], "provider": provider, "model": model,
                          "tokens_in": usage.get("input_tokens", 0), "tokens_out": usage.get("output_tokens", 0),
                          "cost_usd": cost(provider, model, usage, CONFIG["prices"], now) or 0.0,
                          "at": now.isoformat(timespec="seconds")})
        cache_path.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    return {p["path"]: cache.get(digest[p["path"]]) for p in pages}, costs


def page_figures(folder: Path, pages: list, drafts: dict) -> tuple[dict, list]:
    """The diagrams the writer asked for inside each page (Sonnet, one batch), cached by request."""
    cache_path = folder / "figures.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    wanted = {}
    for p in pages:
        for f in figure_requests(drafts[p["path"]]):
            digest = hashlib.sha256((p["title"] + "\0" + f["request"]).encode()).hexdigest()
            if digest not in cache:
                wanted[digest] = [("text", f"REQUEST:\n{f['request']}\n\nPAGE: {p['title']}\n\n"
                                           + reader_text(drafts[p["path"]]))]
    costs = []
    if wanted:
        provider, model, *options = CONFIG["nodes"]["page_sketch"]
        ids = {f"f{n}": d for n, d in enumerate(wanted)}
        results = call_batch_many(model, key(provider), {cid: wanted[d] for cid, d in ids.items()}, FIGURE_SKETCH,
                                  options[0] if options else None)
        now = datetime.now().astimezone()
        for cid, result in results.items():
            if isinstance(result, Exception):
                continue
            text, usage = result
            try:
                cache[ids[cid]] = parse_json(text)
            except ValueError:
                continue
            costs.append({"node": "page_figure", "unit": ids[cid][:12], "provider": provider, "model": model,
                          "tokens_in": usage.get("input_tokens", 0), "tokens_out": usage.get("output_tokens", 0),
                          "cost_usd": cost(provider, model, usage, CONFIG["prices"], now) or 0.0,
                          "at": now.isoformat(timespec="seconds")})
        cache_path.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    out = {}
    for p in pages:
        out[p["path"]] = {f["request"]: cache.get(hashlib.sha256((p["title"] + "\0" + f["request"]).encode()).hexdigest())
                          for f in figure_requests(drafts[p["path"]])}
    return out, costs


def render_site(state: RunState) -> dict:
    """Pages assembled (front matter and Sources by code), rendered in a test site, report written."""
    folder = OUTPUT / "runs" / state["thread"]
    concepts = {c["id"]: c for c in state.get("concepts", [])}
    sections = {s["id"]: s for s in state["site_index"]["sections"]}
    pages = [p for p in state["plan"]["pages"] if p["path"] in state["drafts"]]
    texts = {path: reader_text(d) for path, d in state["drafts"].items()}   # no control table, requests as words
    headers, header_costs = page_headers(folder, pages, texts)
    sketches, sketch_costs = page_sketches(folder, pages, texts, headers,
                                           set(state.get("last_written") or []) or None)
    figures, figure_costs = page_figures(folder, pages, state["drafts"])
    header_costs += sketch_costs + figure_costs
    today = datetime.now().date().isoformat()
    files = {p["path"]: page_file(p, publish_body(state["drafts"][p["path"]], figures.get(p["path"], {})),
                                  page_units(p, concepts), concepts, sections[p["section"]]["path"],
                                  headers.get(p["path"]), today, sketches.get(p["path"])) for p in pages}
    ok, log = build_site(folder, pages, files, sections)
    sources = yaml.safe_load(Path(state["sources_file"]).read_text())["site"]
    taxonomy = yaml.safe_load((Path(state["sources_file"]).parent / sources["taxonomy"]).read_text())
    # The home page no longer gets an LLM sketch: its watercolour map is drawn from the notes index (site-map.html).
    build_preview(folder / "preview", taxonomy, pages, files,                 # the final site's look (preview.py)
                  (Path(state["sources_file"]).parent / sources["path"]).resolve())
    unresolved = {path: critical(i) for path, i in state["page_issues"].items() if critical(i)}
    costs = state.get("costs", []) + header_costs
    by_node: dict = {}
    for c in costs:
        by_node[c["node"]] = round(by_node.get(c["node"], 0) + c["cost_usd"], 4)
    lines = [f"# Apply report · {state['thread']}", "",
             f"- Pages written: {len(files)} · rewritten after the judge: "
             f"{sum(1 for p in pages if critical(state.get('page_issues_v1', {}).get(p['path'], [])))}",
             f"- Quarto render: {'OK' if ok else 'FAILED'}",
             f"- Unresolved critical issues: {sum(len(v) for v in unresolved.values())} on {len(unresolved)} page(s)",
             f"- Cost of this run by node: " + ", ".join(f"{k} ${v}" for k, v in by_node.items()),
             f"- Total of this run: ${sum(c['cost_usd'] for c in costs):.3f}", ""]
    for path, items in unresolved.items():
        lines.append(f"## ⚠ {path}")
        lines += [f"- [{i.get('type')}] {i.get('explanation')} (source: {i.get('source_quote')})" for i in items]
    if not ok:
        lines += ["## Quarto", "```", log, "```"]
    (folder / "apply_report.md").write_text("\n".join(lines) + "\n")
    return {"costs": header_costs, "report": {"pages": len(files), "render_ok": ok, "unresolved": len(unresolved),
                       "site": str(folder / "preview" / "_site" / "index.html")}}


def review_diff(state: RunState) -> dict:
    """Second interrupt: Saloua reads the rendered pages, then approves or rejects with comments."""
    decision = interrupt({"site": state["report"]["site"], "report": str(OUTPUT / "runs" / state["thread"] / "apply_report.md")})
    if isinstance(decision, dict) and decision.get("decision") == "reject":    # back to writing, with the comments
        return {"review": decision, "write_tries": 0}
    return {"review": {"decision": "approve"}}


def after_review(state: RunState) -> str:
    return "write_pages" if state.get("review", {}).get("decision") == "reject" else END


def build(checkpointer):
    for judge_node, producer in (("judge_notes", "read_lesson"), ("judge_concepts", "extract_concepts")):
        if CONFIG["nodes"][judge_node][0] == CONFIG["nodes"][producer][0]:
            raise SystemExit(f"{judge_node} must use another provider than {producer} (config.py, nodes)")
    g = StateGraph(RunState)
    g.add_node("load_sources", load_sources)
    g.add_node("unit", unit_graph())
    g.add_node("fusion", fusion)
    for name, fn in (("build_site_index", build_site_index), ("cluster_concepts", cluster_concepts),
                     ("route_concepts", route_concepts), ("review_plan", review_plan), ("write_pages", write_pages),
                     ("check_pages", check_pages), ("render_site", render_site), ("review_diff", review_diff)):
        g.add_node(name, fn)
    g.add_edge(START, "load_sources")
    g.add_conditional_edges("load_sources", fan_out, ["unit"])
    g.add_edge("unit", "fusion")
    for a, b in (("fusion", "build_site_index"), ("build_site_index", "cluster_concepts"),
                 ("cluster_concepts", "route_concepts"), ("route_concepts", "review_plan"),
                 ("review_plan", "write_pages"), ("write_pages", "check_pages"), ("render_site", "review_diff")):
        g.add_edge(a, b)
    g.add_conditional_edges("check_pages", after_check, ["write_pages", "render_site"])
    g.add_conditional_edges("review_diff", after_review, ["write_pages", END])
    return g.compile(checkpointer=checkpointer)


def main() -> None:
    parser = argparse.ArgumentParser(prog="lesson_notes.graph")
    parser.add_argument("--sources", default="sources.yaml")
    parser.add_argument("--thread", help="Run name; the same name resumes the same run.")
    parser.add_argument("--check", action="store_true",
                        help="Only fetch and check the sources (free): words, images and alerts per source.")
    parser.add_argument("--only", help="Only the units whose folder contains this text.")
    parser.add_argument("--resume", action="store_true", help="Resume after editing plan.yaml.")
    parser.add_argument("--reject", help="With --resume at the review: comments for the writer (text).")
    parser.add_argument("--pages", help="With --reject: only these pages (comma-separated paths or name parts).")
    parser.add_argument("--retry", action="store_true", help="Continue a run that stopped on an error.")
    args = parser.parse_args()
    if args.check:
        check_sources(str(Path(args.sources).resolve()), args.only or "")
        return
    if not args.thread:
        parser.error("--thread is required (or use --check)")
    (OUTPUT / "runs").mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(OUTPUT / "runs" / "checkpoints.sqlite", check_same_thread=False)
    graph = build(SqliteSaver(connection))
    run = {"configurable": {"thread_id": args.thread}, "recursion_limit": 60, "max_concurrency": 4}
    if args.retry:
        state = graph.invoke(None, run)
    elif args.resume and args.reject:
        pending = graph.get_state(run).values
        paths = [p["path"] for p in pending["plan"]["pages"] if p["path"] in pending.get("drafts", {})]
        wanted = {part.strip().removesuffix(".qmd") for part in (args.pages or "").split(",") if part.strip()}
        chosen = [p for p in paths if not wanted or Path(p).stem in wanted]   # exact page names only
        state = graph.invoke(Command(resume={"decision": "reject", "comments": args.reject, "pages": chosen}), run)
    elif args.resume:
        state = graph.invoke(Command(resume="approve"), run)
    else:
        state = graph.invoke({"sources_file": str(Path(args.sources).resolve()), "only": args.only or "",
                              "thread": args.thread}, run)
    print(json.dumps(state.get("summary"), indent=2))
    if state.get("__interrupt__"):
        print("\nStopped for review:", state["__interrupt__"][0].value)
    if state.get("report"):
        print("Report:", state["report"])
    costs = state.get("costs", [])
    print(f"Cost of this run: ${sum(c['cost_usd'] for c in costs):.4f} ({len(costs)} calls)")


if __name__ == "__main__":
    main()
