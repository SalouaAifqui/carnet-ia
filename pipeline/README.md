# Carnet IA pipeline

Turns sources (course lessons, web articles, papers, YouTube videos) into Carnet IA pages:
our own synthesis articles, each with a blackboard sketch, "In 30 seconds" and key concepts.
Built as a LangGraph graph that stops twice for the site owner: on the plan, and on the pages.

```
START → load sources → Send (one per unit: lesson, article, video)
      → read ⇄ judge notes → extract concepts ⇄ judge concepts        (one correction at most)
      → fusion → site index (taxonomy.yaml) → group concepts → plan of pages
      → [plan.yaml: owner approves]                                    (interrupt 1)
      → write pages ⇄ check (code + judge) → headers, sketches, render
      → [pages: owner approves or rejects with comments]               (interrupt 2)
```

## Run

```bash
pip install -r requirements.txt          # plus ffmpeg and tesseract on the system
python -m lesson_notes.graph --sources sources.yaml --check             # free: is every source readable?
python -m lesson_notes.graph --sources sources.yaml --thread my-run      # stops on the plan
# read output/runs/my-run/plan.md, edit plan.yaml, then:
python -m lesson_notes.graph --thread my-run --resume                    # writes and checks the pages
python -m lesson_notes.graph --thread my-run --resume --reject "comments" --pages page-name
python -m lesson_notes.preview --thread my-run                           # the site preview
```

API keys are read from the environment (`ANTHROPIC_API_KEY`, `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`)
or from a `.env` file, never written anywhere. Course videos, slides and notes stay in `output/`,
which is never committed (authors' rights): only the written pages reach the site.

## Writing v5 (one pass, checked by code)

```bash
python -m lesson_notes.article output/<course>/<lesson>      # plan + coverage + anchored article, checks, review sheet
python -m lesson_notes.evalset                               # the reference set (TabPFN L7, Skills), compared with the last run
```

Open `output/<course>/<lesson>/pipeline/review.html`: a critical alert blocks the article. Rules and the
method they come from: `docs/writing-rules.md`. Corrections from reviews go in `rules/corrections.md`.

## Files

| File | Role |
|---|---|
| `sources.yaml` | the sources of a run |
| `taxonomy.yaml` | the site's sections, a closed list |
| `docs/style.md` | the writing style of the pages |
| `lesson_notes/adapters.py` | step 1 for each kind of source (DeepLearning.AI, article, YouTube) |
| `lesson_notes/frames.py`, `filter.py`, `align.py` | video: images, cleaning, transcript per image |
| `lesson_notes/prompts.py` | every instruction given to a model |
| `lesson_notes/graph.py` | the LangGraph graph, its nodes and its two stops |
| `lesson_notes/judges.py` | LLM judges whose quotes are checked by code |
| `lesson_notes/plan.py` | plan.yaml and plan.md, with alerts computed by code |
| `lesson_notes/writer.py` | page files: front matter, header blocks, sketch, sources |
| `lesson_notes/preview.py` | the site structure from the taxonomy (preview or publication) |
| `lesson_notes/assets/sketch.html` | draws the blackboard sketches in the browser (rough.js) |
| `lesson_notes/article.py`, `article_prompts.py` | v5: write_article, code checks, review sheet, publication text |
| `lesson_notes/evalset.py`, `eval/reference.yaml` | the reference set and its expectations |
| `lesson_notes/config.py` | models per node, prices, thresholds |
