"""Publish written pages to the site repository: one branch and one pull request per page (or per
batch), never pushed to main directly. The site owner merges on GitHub; a merged page goes live.

python -m lesson_notes.publish --thread phase-a-7 --pages tabular-data-and-prediction-tasks
"""
from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

import yaml

from .config import ROOT

AUTHOR = ["-c", "user.name=SalouaAifqui", "-c", "user.email=44342547+SalouaAifqui@users.noreply.github.com"]
TRAILER = "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"


def run(cmd: list[str], cwd: Path) -> str:
    env = None
    if cmd[0] == "gh":
        import os
        env = {k: v for k, v in os.environ.items() if k != "GH_TOKEN"}
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True, env=env).stdout.rstrip("\n")


def page_text(source: Path, order: int, sidebar: str) -> str:
    text = source.read_text()
    head, _, body = text[3:].partition("\n---")
    meta = yaml.safe_load(head)
    meta.update(order=order, sidebar=sidebar)
    return "---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=110) + "---" + body


def publish(thread: str, paths: list[str], repo: Path, branch: str, title: str, body: str,
            message: str | None = None, with_pipeline: bool = False) -> str:
    """Write the pages on a new branch from main, push it, open a pull request. Returns its URL."""
    runs = ROOT / "output" / "runs" / thread
    plan = yaml.safe_load((runs / "plan.yaml").read_text())
    order = {p["path"]: p["order"] for p in plan["pages"]}
    dirty = [l[3:] for l in run(["git", "status", "--porcelain"], repo).splitlines()]
    if any(not (with_pipeline and d.startswith("pipeline/")) for d in dirty):
        raise SystemExit("The site repository has uncommitted changes outside pipeline/: stopped.")
    run(["git", "switch", "-q", "main"], repo)
    run(["git", "pull", "-q", "--ff-only", "origin", "main"], repo)
    run(["git", "switch", "-q", "-c", branch], repo)
    for path in paths:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(page_text(runs / "site" / path, order[path], path.split("/")[0]))
    run(["git", "add", *paths, *(["pipeline"] if with_pipeline else [])], repo)
    run(["git", *AUTHOR, "commit", "-q", "-m", (message or title) + TRAILER], repo)
    run(["git", "push", "-q", "-u", "origin", branch], repo)
    url = run(["gh", "pr", "create", "--base", "main", "--head", branch, "--title", title, "--body", body], repo)
    run(["git", "switch", "-q", "main"], repo)
    return url


def update(thread: str, paths: list[str], repo: Path, branch: str, message: str, with_pipeline: bool = False) -> None:
    """Push a new version of pages onto an existing pull request branch (after comments or a fix)."""
    runs = ROOT / "output" / "runs" / thread
    order = {p["path"]: p["order"] for p in yaml.safe_load((runs / "plan.yaml").read_text())["pages"]}
    dirty = [l[3:] for l in run(["git", "status", "--porcelain"], repo).splitlines()]
    if any(not (with_pipeline and d.startswith("pipeline/")) for d in dirty):
        raise SystemExit("The site repository has uncommitted changes outside pipeline/: stopped.")
    run(["git", "fetch", "-q", "origin", branch], repo)
    run(["git", "switch", "-q", branch], repo)
    run(["git", "pull", "-q", "--ff-only", "origin", branch], repo)
    for path in paths:
        (repo / path).write_text(page_text(runs / "site" / path, order[path], path.split("/")[0]))
    run(["git", "add", *paths, *(["pipeline"] if with_pipeline else [])], repo)
    run(["git", *AUTHOR, "commit", "-q", "-m", message + TRAILER], repo)
    run(["git", "push", "-q", "origin", branch], repo)
    run(["git", "switch", "-q", "main"], repo)


def main() -> None:
    parser = argparse.ArgumentParser(prog="lesson_notes.publish")
    parser.add_argument("--thread", required=True)
    parser.add_argument("--pages", required=True, help="Comma-separated parts of page paths.")
    parser.add_argument("--repo", default=str(ROOT.parent / "carnet-ia-refonte"))
    args = parser.parse_args()
    plan = yaml.safe_load((ROOT / "output" / "runs" / args.thread / "plan.yaml").read_text())
    paths = [p["path"] for p in plan["pages"] if any(part in p["path"] for part in args.pages.split(","))]
    slug = re.sub(r"[^a-z0-9]+", "-", Path(paths[0]).stem)[:40]
    print(publish(args.thread, paths, Path(args.repo), f"agent/page-{slug}", f"New page: {paths[0]}", "New page."))


if __name__ == "__main__":
    main()
