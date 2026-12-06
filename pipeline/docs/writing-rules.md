# Writing rules and method of pipeline v5

`write_article` (lesson_notes/article.py) replaces the chain extractor → notes judge → writer: one
model reads the whole source (narration and images) and writes the article in one pass. The rules are
in its prompt (`lesson_notes/article_prompts.py`); this page says where each one comes from.

Two references, decided by Saloua on 2026-12-06:

- **the two reference lessons** (TabPFN lesson 7, AI Odyssey « Skills »): the narrative plan, the
  visual language and the rules on numbers, after the errors of the TabPFN v1 article;
- **how AI Odyssey produces its films**: « Made by AI. Almost. How AI Odyssey Is Produced »
  (https://www.youtube.com/watch?v=G2phE7vxhx0, 17 min, Nov. 2026). Its point: production cost drops
  to zero, verification cost does not. What makes the result reliable is the method around the tools.

## What the AI Odyssey film does, and what we take from it

| In the film | In pipeline v5 |
|---|---|
| A written skill per job: what to do, **what proof closes the step**, when to stop and ask. | Each step writes a file that code can check: plan, coverage table, conflicts, article with anchors. A step is closed by code checks, not by the model saying it is done. |
| "An agent can tell you it listened to a file when all it did was read its length. We learned to **ask for proof, not for reports**." | The model's coverage table and anchors are verified against the source: every segment listed, every anchor inside its segment, every number found in the narration or on the screen of the segment it points to. |
| 14 steps, 13 moments where the pipeline waits for a human. "The agents do the work. Every go stays ours." | Saloua decides on the review sheet (`pipeline/review.html`), not on the whole text: alerts, numbers → anchors, plan, conflicts, coverage, visuals with their source image. |
| "If one rule fails, **nothing ships**." Every frame is checked before anything leaves. | A critical alert blocks the article (`status: blocked`); `publishable()` refuses it. Only a judge verdict "false alarm" with a quote from the source clears an alert. |
| Voice in short blocks, one idea each: "if a block is wrong, we regenerate the block. **We never cut inside a take.**" | `--fix` rewrites only the section that failed, with its alerts, and checks again. |
| "Every correction ends up in **a file the agents read before the next job**. The same mistake shouldn't come back twice." | `rules/corrections.md`: one line per correction, appended to the prompt of every article. |
| A **design system** frozen after improvising each time: 6 colours, 3 fonts, components, motion. "Freedom produces drafts. Rules produce a style." | A fixed visual language: one recurring object of the domain in every visual, fixed colour roles (coral = failure/before, teal = fix/after, grey = neutral, one accent), the problem chart reused for the results. |
| Code instead of generated pictures: "less magic, total control, the same input gives the same frame." | Visuals are regenerated from data or code first, redrawn from the source image second, explained by a diagram of ours third. Never drawn from the text description of another visual. |
| "Every picture is placed **on the spoken words**, not on estimates." | A visual sits exactly where the text talks about it; the text says where to look instead of describing it. |
| "Everything shown on screen is real… rebuilt from a real screenshot, **not invented**." | A screen, an interface or a result shown as real is redrawn from a real image of the source; a diagram of ours says so in its caption. |
| "When two sources disagree, **both claims stay visible**." | The `<conflicts>` block declares every contradiction; code blocks an article that keeps only one side. |
| "We show our work: the source, the method, the human decisions, **so that anyone can check**." | Anchors become small timestamp links to the source on publication (YouTube), so a reader can check a number in one click. |
| Faceless: "every second of the picture can explain something." | One visual per idea (Saloua, 2026-12-06), each with about 80 words of text around it; no decorative picture. |
| A conversation "asks the obvious question, repeats the key idea, tells you **why it matters before how it works**." | Transitions are the reader's questions; why before how; the order follows the reader's question, not the source. |
| The reference set: the agents check every frame before release. | `eval/reference.yaml` + `python -m lesson_notes.evalset`: the two reference lessons are written again after every change of prompt or model, scored and compared with the last run. |

## The story (reference lessons)

- The hook is a paradox or a surprising question, with one or two anchored numbers at most.
- Experience before concept: the reader makes the reasoning (or the mistake) on the running example,
  then the term is named in a callout at that moment ("Failure 1 of 2: …").
- One metaphor; one running example introduced early and reused in the results.
- Order of the reader's question: what happens → why → how it works or is fixed → does it work →
  limits → what to do. A limits section is mandatory; the end asks the reader a practical question.
- Section titles are verbs. No visible scaffolding headings ("Reading", "Mechanism").

## Text

- The visual shows; the text gives causes, definitions, consequences and nuances.
- About 80 words per visual (40 to 250); the central mechanism gets the most.
- Each number shown is interpreted once (what it measures, what to compare it with).
- An intuition that is not in the source is marked ("One way to see it").

## Numbers and sources (checked by code)

| Rule | Check |
|---|---|
| Every number and key claim is anchored (`[S7 · 2:59]`, `[S4 · §Results]`). | critical if a number has no anchor |
| The anchor points to where the reader can check it. | critical if the time is outside the segment; minor if the number is in the source but not in that segment |
| No number outside the source. | critical; numbers said in words ("four and a half", "thirty six percent") are recognised, timestamps, model names (TabPFN-4) and years are ignored |
| Keep the scale ("millions" stays "millions"). | critical if a scale word is not in the source |
| Never read a value off a chart, unless written "≈ … (read from the figure)". | listed on the sheet to check on the image |
| Never compute in the text: `{calc: 92.5 - 36}`. | computed by code, listed on the sheet |
| Every segment is covered or omitted with a reason. | critical if a segment is missing; minor if a long segment is omitted |
| Contradictions of the source are shown, never settled. | critical if a declared conflict keeps one side |

## Open decisions (Saloua)

Language of the articles (English for now, `article_language` in config), interactive visuals in
Quarto and their style, routing of a lesson to one or several pages, which source wins when a video and
its paper differ, the reference page given as a style example (`style_reference` in config).
