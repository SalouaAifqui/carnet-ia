# Carnet IA

A technology watch on applied AI, published at **https://salouaaifqui.github.io/carnet-ia/**

Each page is our own synthesis article on one notion, written from everything we have read on it
(courses, papers, articles, videos), with a blackboard sketch, an "In 30 seconds" summary, the key
concepts, and its sources at the end.

## What's in this repository

| Folder | What it contains |
|---|---|
| `inside-models/`, `ground-with-data/`, `build-agents/`, `measure/`, `ship/`, `toolbox/` | The six tracks of the site. Each track page lists its sections; each page lives in the folder of its section, e.g. `inside-models/foundation-model-map/tabular/`. |
| `pipeline/` | **The pipeline that writes the pages** (LangGraph): sources → notes → concepts → plan → pages, with two approvals by the site owner. See [`pipeline/README.md`](pipeline/README.md). |
| `pipeline/taxonomy.yaml` | The structure of the site: tracks, sections, subsections (a closed list). |
| `assets/` | Site design (colors, fonts, logo). |
| `_scripts/`, `_filters/`, `_includes/`, `_templates/` | Reading layout: reading times, meta line, progress, numbered paths, blackboard sketches. |
| `docs/` | Design notes. |
| `.github/` | Site publishing. |

## How the site is built

The site is built with [Quarto](https://quarto.org). Every push to `main` rebuilds and publishes it
through GitHub Actions (`.github/workflows/publish.yml`). Branches named `agent/…` with an open pull
request get a preview under `/preview/pr-<number>/`.
