"""The reference set (eval/reference.yaml): write, check and score the reference lessons, and compare
with the last run, so a change of prompt or model is measured instead of guessed.

    python -m lesson_notes.evalset [--no-write] [--only tabpfn-l7] [--judge]
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

import yaml

from . import article
from . import config as cfg

EVAL = cfg.ROOT / "eval"


def score(lesson: dict, state: dict, text: str) -> dict:
    """What the reference expects, checked by code. Each failure is named."""
    failures = []
    coverage = state.get("coverage") or {}
    for sid, why in (lesson.get("must_cover") or {}).items():
        target = str(coverage.get(sid, "missing"))
        if target == "missing" or target.lower().startswith("omitted"):
            failures.append(f"{sid} not covered ({why}): {target}")
    plain = article.ANCHOR.sub("", text).lower()
    for words in lesson.get("must_not_say") or []:
        if words.lower() in plain:
            failures.append(f"says « {words} »")
    for words in lesson.get("must_say") or []:
        if words.lower() not in plain:
            failures.append(f"does not say « {words} »")
    for rule in lesson.get("numbers") or []:
        for sentence in article.sentences(article.prose(text)):
            if rule["number"] in sentence:
                if rule.get("must_match") and not re.search(rule["must_match"], sentence, re.I):
                    failures.append(f"{rule['number']}: does not say what it measured")
                if rule.get("must_not_match") and re.search(rule["must_not_match"], sentence, re.I):
                    failures.append(f"{rule['number']}: wrong context « {sentence[:100]} »")
    declared = " ".join(json.dumps(c) for c in state.get("conflicts") or []).lower()
    for word in lesson.get("conflicts") or []:
        if word.lower() not in declared:
            failures.append(f"conflict on « {word} » not declared")
    alerts = state.get("alerts", [])
    return {"status": state.get("status"), "failures": failures,
            "critical": sum(a["severity"] == "critical" for a in alerts),
            "minor": sum(a["severity"] == "minor" for a in alerts),
            "visuals": len(article.visuals(text)),
            "words": len(re.findall(r"\w+", article.ANCHOR.sub("", article.prose(text)))),
            "cost_usd": round(sum(c.get("cost_usd", 0) for c in state.get("costs", [])), 4)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-write", action="store_true", help="score the last articles, no model call")
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    lessons = yaml.safe_load((EVAL / "reference.yaml").read_text())["lessons"]
    results = {}
    for lesson in lessons:
        if args.only and lesson["name"] != args.only:
            continue
        folder = cfg.ROOT / lesson["folder"]
        if not (folder / "source.json").exists():
            results[lesson["name"]] = {"status": "missing source", "failures": [f"no {folder}/source.json"]}
            continue
        state = article.run(folder, write=not args.no_write, judge=args.judge)
        results[lesson["name"]] = score(lesson, state, (folder / "pipeline" / "article.md").read_text())
    out = EVAL / "results"
    out.mkdir(exist_ok=True)
    previous = sorted(out.glob("*.json"))
    before = json.loads(previous[-1].read_text())["results"] if previous else {}
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
    (out / f"{stamp}.json").write_text(json.dumps({"at": stamp, "prompt": article.system_prompt()[:200],
                                                   "models": {n: cfg.load()["nodes"][n] for n in
                                                              ("write_article", "check_article")},
                                                   "results": results}, indent=2, ensure_ascii=False))
    for name, r in results.items():
        old = before.get(name, {})
        trend = ""
        if old:
            delta = len(r["failures"]) - len(old.get("failures", []))
            trend = " (worse)" if delta > 0 or r.get("critical", 0) > old.get("critical", 0) else \
                    " (better)" if delta < 0 else " (same)"
        print(f"{name}: {r['status']}, {len(r['failures'])} expectation(s) failed, {r.get('critical', '?')} critical "
              f"alerts, {r.get('visuals', '?')} visuals, {r.get('cost_usd', 0)} ${trend}")
        for f in r["failures"]:
            print(f"   ✗ {f}")


if __name__ == "__main__":
    main()
