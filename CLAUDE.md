# Carnet IA

A site (Quarto, published on GitHub Pages) to keep up with applied AI and learn it without watching
hours of video. Pages are written by the pipeline in `pipeline/` from courses, videos, papers and
articles. The site is in English; Saloua (the owner) works in French.

## Rules

- **Never push to `main`.** Work on a branch and open a pull request; Saloua merges.
- Course material (videos, slides, transcripts) stays in `pipeline/output/`, never committed
  (authors' rights). Only written pages, code and expectations (`pipeline/eval/`) are committed.
- API keys come from the environment or a `.env` file (`pipeline/.env`, `~/Documents/AI_Learning/.env`
  on Saloua's Mac). Never write them anywhere.
- Every correction Saloua makes on an article becomes one line in `pipeline/rules/corrections.md`.
- A change to a writing prompt, the rules or a model is measured on the reference set before it is
  proposed: `python -m lesson_notes.evalset`.
- Downloads use the browser's cookies (`yt-dlp`), so ingestion runs on Saloua's Mac, not in the cloud.

## Pipeline

- Writing v5 (`pipeline/lesson_notes/article.py`): ingest (strict slide filter) → classify visuals →
  write_article (one pass, whole source: plan, coverage, conflicts, anchored article) → check (code,
  then a judge on alerts only) → review sheet → publish. A critical alert blocks publication.
  Rules and where they come from: `pipeline/docs/writing-rules.md`.
- The LangGraph graph (`python -m lesson_notes.graph`) still runs v4 (notes → concepts → plan → pages)
  until routing is decided.

## Commands (from `pipeline/`)

```bash
pip install -r requirements.txt                 # plus ffmpeg and tesseract on the system
python -m pytest -q tests                       # free, no API key, no Tesseract needed
python -m lesson_notes <course-or-video> ...    # steps 1-4: download, images, strict filter, alignment
python -m lesson_notes.article output/<course>/<lesson>          # write, check, review sheet
python -m lesson_notes.article output/<course>/<lesson> --check  # check again, free
python -m lesson_notes.article output/<course>/<lesson> --fix    # rewrite only failing sections
python -m lesson_notes.evalset [--no-write]                      # the reference set
```
