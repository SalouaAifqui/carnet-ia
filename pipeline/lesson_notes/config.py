"""Settings. Defaults live here; `config.yaml` (next to this package) overrides any of them."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "output_dir": "output",
    "browser": "chrome",            # whose cookies yt-dlp uses for the logged-in stream
    "subtitle_langs": "en.*,en",    # English subtitles, whatever the exact code (en, en-US…)
    # later steps (thresholds are read from here, so they can be tuned without touching the code)
    "scene_threshold": 0.05,     # 0.25 missed slides with soft transitions
    "min_gap_s": 4.0,               # step 2: at most one image every 4 s (scrolling notebooks and terminals)
    "max_frames": 150,              # step 2: never more images than this per lesson
    "min_free_gb": 1.0,             # stop before the disk gets full
    "min_source_words": 250,        # a source with fewer words is left out with an alert (blocked page,
                                    #   paywall, page built in JavaScript, video without speech)
    "screen_min_code_lines": 3,     # step 4: lines that look like code (import, def, $ …) = a screen
    "screen_min_symbols": 0.06,     # step 4: share of ()[]{}=_: characters = a screen
    "visual_min_drawing": 0.45,     # step 4: share of the slide that is drawing, not text = visual
    "visual_max_words": 12,         # step 4: fewer words than this = visual
    "phash_distance": 5,            # step 3: two images closer than this are duplicates
    "face_min_share": 0.008,        # step 3: a face covering this share of the image or more…
    "face_max_words": 25,           # …with at most this many words of text = instructor on camera
    "background_min_frames": 8,     # step 3: from this many images on, the background is their median
    "merge_alert_s": 60,            # step 3: a slide merged from several images covering more = alert
    "build_kept": 0.95,             # step 3: share of an image's content still in the next one = a build
    "ink_gap": 40,                  # step 3: how far from the page colour a pixel must be to count as content
    "same_pixel": 28,               # step 3: how close two pixels must be to count as unchanged
    "article_language": "English",  # v5: to be confirmed by Saloua (the site is in English today)
    "style_reference": None,        # v5: path of a page whose style the writer follows (from the repo root)
    "image_max_width": 1000,        # step 5: images are resized to this width before being sent
    "models": {                     # step 5: one model per provider (python -m lesson_notes notes --models …)
        "deepseek": "deepseek-flash",
        "openai": "gpt-5.4-mini",
        "claude": "claude-haiku-5-5",   # chosen 2026-11-29: as faithful as Sonnet on lesson 02, 15x cheaper
    },
    "nodes": {                      # graph nodes: [provider, model]; a judge never uses its producer's provider
        "read_lesson": ["claude", "claude-haiku-5-5"],
        "judge_notes": ["deepseek", "deepseek-flash"],
        "extract_concepts": ["claude", "claude-haiku-5-5"],
        "judge_concepts": ["deepseek", "deepseek-flash"],
        "cluster_concepts": ["claude", "claude-haiku-5-5", "low"],   # 3rd value: effort (thinking depth)
        "route_concepts": ["claude", "claude-sonnet-5-5", "medium", "batch"],   # the plan Saloua validates:
                                                                                # Sonnet, through the Batch API (-50 %)
        "write_pages": ["claude", "claude-sonnet-5-5", "low", "batch"],     # one batch for all pages
        "check_pages": ["deepseek", "deepseek-flash"],                      # judge: another provider
        "page_header": ["claude", "claude-haiku-5-5", "low"],               # subtitle, In 30 seconds, key concepts
        "page_sketch": ["claude", "claude-sonnet-5-5", "low", "batch"],     # blackboard sketch of each page and of the home
        "order_pages": ["claude", "claude-haiku-5-5", "low"],               # reading order, general to specific
        # v5 (lesson_notes/article.py): one pass with the whole source, then checks by code
        "write_article": ["claude", "claude-sonnet-5-5", "medium", "batch"],   # plan, coverage, article
        "write_article_fix": ["claude", "claude-sonnet-5-5", "medium"],        # one failing section at a time
        "check_article": ["deepseek", "deepseek-flash"],                       # judge, only on code alerts
    },
    # USD per million tokens [input, output], checked 2026-11-29 on each provider's pricing page.
    # DeepSeek: peak price; off-peak (outside Mon-Fri 01-04 and 06-10 UTC) is half.
    "prices": {
        "deepseek-flash": [0.30, 1.20],
        "gpt-5.4-mini": [0.75, 4.50],
        "claude-sonnet-5-5": [2.00, 10.00],
        "claude-haiku-5-5": [0.10, 0.50],
    },
}


def load() -> dict:
    config = dict(DEFAULTS)
    path = ROOT / "config.yaml"
    if path.exists():
        config.update(yaml.safe_load(path.read_text()) or {})
    return config


def lesson_dir(config: dict, course: str, name: str) -> Path:
    return ROOT / config["output_dir"] / course / name
