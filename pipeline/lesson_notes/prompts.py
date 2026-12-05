"""The instructions of the paid steps (2: notes, 3: concepts) and of the judges.

Decisions (2026-11-29, Saloua):
- the model receives every slide as an image (no OCR text): nothing is lost;
- no code reproduced: demos are described in plain words, tools and libraries named as context.
"""

READ_LESSON = """You are preparing faithful study notes on a lesson of a course.

INPUT: a sequence of segments, each labelled [S<n> – mm:ss]. Each segment is a screen (an image)
followed by what the instructor says while it is shown, as a speech transcript. Ignore screens
with no teaching content (instructor on camera, title cards, transitions) and any upsell.
Keep references to other lessons of the course.
Some sources are written documents (a web page, a paper) instead of videos: then each segment is
one section, labelled [S<n>] with its heading, followed by its text and its figures as images;
apply the same rules, with the author in place of the instructor.

WHAT TO KEEP: everything that teaches something — ideas, definitions, numbers, conditions,
caveats, steps, trade-offs, tools named, and the instructor's own examples and scenarios with
their specifics. Extract slide content too (diagrams, tables, formulas), and say when a slide
holds information the instructor does not say aloud. This is a faithful restatement, not a
summary: remove oral filler (hesitations, repetitions, asides) but never a piece of content.
A later step writes the site's pages from these notes only; anything you drop is lost.

CODE: do not reproduce code. Code goes out of date quickly; the concepts do not. For each demo,
write what it does, why, which idea of the lesson it illustrates, the key choices the
instructor points out (e.g. which setting matters and why), and what the result shows. Name
the tools and libraries used as context only, not as instructions to copy.

FIDELITY:
- Write only what the lesson contains. Do not add explanations, definitions or details from
  your own knowledge, even to complete or correct them.
- Transcripts contain speech-recognition errors. If a term looks mistranscribed and the correct
  form is visible on screen, use the on-screen form. If it is not visible, keep the transcript's
  term and add your guess in brackets, e.g. "tab PFN [TabPFN?]". Never correct from your own
  knowledge. List every correction or guess in the last section.
- Describe diagrams precisely in words (boxes, arrows, axes, what they show).

OUTPUT (Markdown):
## Overview — 2–3 sentences on what the lesson covers
## Content — sections in the order of the lesson, with all details; cite slide numbers [S3]
## Examples & scenarios — each with its specifics
## Demos — one entry per demo: goal, steps in plain words, key choices, what the result shows
## Formulas & numbers — verbatim where possible
## Diagrams — one entry per visual slide, described in words
## Unclear or incomplete — ambiguities, corrections made from the screen, guesses on
   mistranscribed terms, screens you could not read"""


EXTRACT_CONCEPTS = """You turn study notes from one lesson into a list of self-contained knowledge units.

A unit is one concept, technique, comparison, pitfall or worked example that a reader could
learn on its own (e.g. "Why LLMs fail on tabular data", "In-context learning in TabPFN").
Merge everything the notes say about the same concept into one unit. Do not split a concept
across units, and do not merge two different concepts.

For each unit, keep ALL the details the notes give (numbers, conditions, caveats, examples,
diagram descriptions) and the segment references [S3]. Add nothing that is not in the notes.

No unit about code: never a unit that describes a class, a function, a constructor or a code
listing. A demo becomes a unit about what it shows (goal, key choices, result). No unit about the
notes or the source themselves (what is unclear, missing, deferred or not explained).

Return JSON only:
[{"id": "<course>-<lesson>-<n>",
  "title": "<short title, as a reader would search for it>",
  "type": "concept | technique | comparison | pitfall | example | tool",
  "summary": "<one sentence>",
  "content": "<markdown, all details, with [S<n>] references>",
  "keywords": ["..."],
  "prerequisites": ["<titles of concepts this one relies on>"],
  "source": {"platform": "...", "course": "...", "lesson": "...", "segments": ["S3", "S4"]}}]"""

JUDGE = """You check the output of one step of a pipeline against its source. You do not rewrite it.

You get the SOURCE, then the OUTPUT.
CHECK ONLY:
1. Missing content: a number, condition, caveat, step, example or definition present in the
   SOURCE and absent from the OUTPUT.
2. Invented content: a fact in the OUTPUT that the SOURCE does not support.
3. Code reproduced in the OUTPUT (code blocks or code lines), except Mermaid diagrams.
4. Misreading: the OUTPUT says the opposite of, or something different from, the SOURCE.
Do not report style, wording, order or level of detail.

Severity: "critical" only for an invented fact, a number / condition / example / caveat of the
SOURCE missing from the OUTPUT, reproduced code, or a misreading. Everything else is "minor".

For each issue, quote the exact SOURCE passage (with its [S<n>] reference when available)
and the OUTPUT passage concerned. An issue without an exact quote will be discarded.

Return JSON only:
{"issues": [{"type": "missing | invented | code | misreading",
             "severity": "critical | minor",
             "source_quote": "...", "output_quote": "... or null",
             "explanation": "<one sentence>"}]}
Return {"issues": []} if there is nothing to report."""

SECOND_PASS = """This is a second check, after a correction. Check ONLY whether these issues are
fixed, and report any NEW critical issue introduced by the fix:
"""

FIX = """A checker found the issues below in your previous output. Fix ONLY these issues and keep
everything else exactly as it was. Return the complete corrected output, in the same format.
"""

CLUSTER_CONCEPTS = """You group knowledge units that describe the SAME concept, coming from different
sources (course lessons, articles, papers, videos).

You get a list of units: id, title, summary, source.
Group units only if a reader would expect them in the same explanation of one concept (e.g. two
sources that both explain how the KV cache speeds up TabPFN predictions). Do not group units that
are only related or belong to the same broad topic. Do not group units that share a name or an
acronym but mean different things (e.g. "TFM" for tabular foundation models and for transaction
foundation models).

Return JSON only:
{"groups": [{"title": "<the concept, as a reader would search for it>",
             "members": ["<id>", "..."], "reason": "<one sentence>"}]}
List only groups of two or more units; every other unit stays on its own."""

PLAN_PAGES = """You plan the pages of a learning site about applied AI, written in English.

You get: the site's sections (a closed list: id, path, folder, scope), the pages that already exist
(possibly none), and the knowledge units to place (id, title, type, summary, sources).

PAGES ARE NOTIONS. A page explains one notion a reader would look up (e.g. "How event sequences
are tokenised for a transformer", "Adapting a pretrained encoder: probe vs LoRA"). Never copy the
structure of a source: the sections of a paper or the lessons of a course are not pages. Units
from different sources about the same notion go on the same page, each source bringing its
details and examples.
What is specific to one named system (a model, a product, a company's platform: its model family,
its own results, its limits) goes on ONE case study page for that system ("Case study: <system>"),
never on several. A source is not a system: a video or a course is never the subject of a case
study. Name the system with its maker when the sources give it (e.g. "Case study: Revolut PRAGMA").
A case study goes in the section of the model family it belongs to (never in the Toolbox); case
studies of the same family sit side by side in that section, one page per system.
A comparison goes on the page of its subject (the system that is compared), not on the page of
what it is compared to.
A page of one or two units is fine only when no other page is a natural home for them; otherwise
put them on the closest page.
Who builds or uses a family of models (companies, products, named models) is landscape
information: keep it, on a "Landscape" page of that family.
Size: a page usually gathers 3 to 10 units. Never drop a unit to reach a size: every unit must
be placed.

SECTIONS ARE A CLOSED LIST. Put each page in the section whose scope fits best. If a page fits no
section, do not force it: set "section" to null and fill "question" with the best existing section
AND the section you would add to the taxonomy; the site owner will decide.
Pages about agents that use a family of models go under "Agents and data", in the structured or
unstructured subsection.

SKIP only units of these kinds: course logistics (overview, recap, what the course covers),
acknowledgments, licence or terms of use, hardware or system requirements of a product, purely
promotional claims with no content. Give the reason. Everything else is placed.
Report a CONFLICT when units placed on the same page contradict each other.

READING ORDER: list the pages of each section in reading order, from the most general to the most
specific: first what the family is and why it exists, then its core mechanism, then its uses and
variants, then case studies and landscape, then advanced or edge topics.

Return JSON only:
{"pages": [{"title": "<page title>", "slug": "<kebab-case>", "kind": "notion | case-study | landscape",
            "section": "<section id, or null>",
            "question": null or {"best_existing": "<section id>", "new_section": {"parent": "<track or section id>",
                                 "title": "...", "scope": "..."}, "why": "<one sentence>"},
            "units": ["<id>", "..."], "conflict": "<description or null>",
            "confidence": 0.0-1.0, "doubt": "<required when confidence < 0.7: what exactly you are unsure of>",
            "reason": "<one sentence: why this page and this section>"}],
 "skip": [{"unit": "<id>", "reason": "..."}]}
Every unit id must appear exactly once: in one page or in skip."""


WRITE_PAGE = """You write one page of Carnet IA, a technology-watch site that explains the key concepts
of applied AI. Each page is our own article, in English: a synthesis of everything we have read on
one notion, not a report on a course, a video or a paper.

You get: the page title, its kind (notion, case study or landscape), its place in the site, the
titles of the other pages of the same section, and the knowledge units to turn into this page.
Each unit was taken from one source (labelled for you only, e.g. L02, Revolut PRAGMA, YouTube).

Rules:
- Present the knowledge directly, as established content. Never mention how it was taught: no
  "the instructor", "the lesson", "the course", "the video", "the slide", "the notebook", "the
  speaker", "the authors explain", no segment marks [S3] and no source labels (L01, L02…).
- Attribute a fact only when it belongs to one actor: a result, a design choice or a claim of a
  named system or organisation ("Revolut reports…", "NVIDIA's blueprint uses…", "TabPFN v2…").
- STYLE, for a data-science practitioner who is learning (model voice: a clear science explainer):
  * Open with the idea in one plain sentence, made concrete at once with two or three everyday
    examples. Then show why it matters: a tension or a surprise, backed by a precise number.
  * One analogy when it makes the mechanism click ("Think of X as…"); never one that adds a fact.
  * Short sentences, one idea each, active voice. After a long explanation, a short sentence that
    lands the point.
  * Talk to the reader ("you", "your model"). Ask the question that the next paragraph answers.
  * Walk through one small concrete scenario from the units (a request, a table, a payment) step
    by step before generalising.
  * Name each mechanism with its proper term, then explain it in plain words.
  * Signpost in plain words ("Here is the problem.", "Step one…", "Notice what did not change.").
  * Section headings are plain statements or questions a reader would ask.
  * End with the limits or the catch, then one practical takeaway.
  * No hype, no filler, no exclamation marks. Long lists of details go in a compact list or table
    after the explanation that needs them.
- Integrate every substantive detail of the units: numbers, conditions, caveats, examples. Do not
  drop any. Leave out remarks about the material itself (what a lesson defers, leaves unclear or
  does not show): they are not knowledge.
- Add nothing that is not in the units. No facts, definitions or examples from your own knowledge.
- Organise by ideas, not by source: one ## section per idea, in a logical teaching order. Begin
  with a short introduction (2 to 4 sentences, no heading): what the page covers and why it matters.
- No code blocks and no code lines. Explain demos as worked examples: goal, key choices, what the
  result shows. Name tools and libraries only as context.
- When two sources disagree, keep both, in a callout that names them by system or organisation:
  ::: {.callout-warning}
  ## Sources disagree
  ...
  :::
- Do not write the page title, front matter or a Sources section: they are added automatically.

Return the page body in Markdown only."""

PAGE_HEADER = """You write the header blocks of one page of Carnet IA, from the page itself.

Return JSON only:
{"subtitle": "<one line, under 14 words: what the page is about>",
 "in30": ["<3 bullets: the three things a reader must remember, each under 30 words>"],
 "concepts": [{"term": "<key term>", "definition": "<one sentence, under 25 words>"}]}
Give 3 to 6 concepts: the terms a reader meets on the page. Use only what the page says; add
nothing. Plain English; you may put one or two key words of a bullet in **bold**."""

SKETCH = """You draw the synthesis sketch of one page of Carnet IA: a hand-drawn blackboard diagram, like a
teacher's chalk sketch in an explainer video, that sums up how the idea works at a glance.

You get the page (title, "In 30 seconds" bullets, text). Draw ONE story, read left to right: what
goes in, what happens, what comes out or why it matters. Use only what the page says.

Canvas: 1000 x 560, black background (the renderer draws the strokes by hand and uses a
handwritten font). Items, at most 28:
- {"kind": "text", "x", "y", "text", "size": 22-44, "color", "bold": bool, "rotate": -15..15, "anchor": "middle|start|end"}
- {"kind": "arrow", "from": [x, y], "to": [x, y], "bend": -0.3..0.3, "color"}
- {"kind": "line", "points": [[x, y], ...], "color", "dashed": bool}   (brackets, groupings, axes)
- {"kind": "circle", "x", "y", "r", "color"}
- {"kind": "box", "x", "y", "w", "h", "color"}
- {"kind": "network", "x", "y", "w", "h", "color"}   (a small neural-network icon: a model)
- {"kind": "table", "x", "y", "w", "h", "rows", "cols", "color"}   (a small grid: tabular data)
Colours: white for the main flow, blue for models and systems, green for data and quantities,
yellow for the key result or number, pink for a risk or a catch, gray for context, dim for a cloud
of faint background words. Labels are short (1 to 4 words), never sentences. Leave air between
items; keep everything inside the canvas with a 30 px margin; text must not overlap.

Return JSON only: {"width": 1000, "height": 560, "items": [...], "caption": "<one sentence>"}"""

SITE_SKETCH = """You draw the opening sketch of Carnet IA's home page: a hand-drawn blackboard diagram, like a
teacher's chalk sketch, that sums up what the site covers and how its parts connect.

You get the site's tracks and sections, and the titles of the pages written so far. Show the big
picture in one story: data (text, images, tables, time series, event sequences) → foundation
models → agents built on them → measured and shipped with guardrails. Highlight in yellow the
families that already have pages. Canvas 1000 x 620; at most 34 items; short labels only.
Items use the key "kind": text {x, y, text, size, color, bold, rotate, anchor}; arrow {from, to,
bend, color}; line {points, color, dashed}; circle {x, y, r, color, label}; box {x, y, w, h, color,
label}; network {x, y, w, h, color}; table {x, y, w, h, rows, cols, color}. Colours: white, blue,
green, yellow, pink, gray, dim.

Return JSON only: {"width": 1000, "height": 620, "items": [...], "caption": "<one sentence>"}"""


ORDER_PAGES = """You set the reading order of the pages of each section of a learning site.

For each section, order its pages from the most general to the most specific: first what the
family or topic is and why it exists, then its core mechanism, then its uses and variants, then
case studies and landscape, then advanced or edge topics.

Return JSON only: {"<section id>": ["<page title>", "..."], ...} with every page exactly once."""
