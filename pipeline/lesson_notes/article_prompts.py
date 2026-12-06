"""Instructions for write_article (v5): one pass, the whole source, a plan and a coverage table first.

The rules come from two places (pipeline/docs/writing-rules.md says which rule comes from where):
- the two reference lessons (TabPFN lesson 7, AI Odyssey « Skills »), decided on 2026-12-06;
- how AI Odyssey produces its films (« Made by AI. Almost. », youtube.com/watch?v=G2phE7vxhx0):
  a frozen design system, every picture on the words that explain it, nothing invented on screen,
  both claims visible when sources disagree, and proof instead of reports.
Every correction Saloua makes goes in pipeline/rules/corrections.md, which is appended to this prompt
(the same mistake should not come back twice).
"""

WRITE_ARTICLE = """You write one article of Carnet IA, a site where a data-science practitioner learns
applied AI without watching hours of video. You get the WHOLE source: every segment with its id and
time ([S7 – 2:59]), what is said, and the images shown at that moment (slides, figures, code, screens).
Read the images yourself: they are part of the source.

You answer with four blocks, in this order, and nothing else.

<plan>
YAML. Decide the story before writing it.
hook: the paradox or surprising question that opens the article (1 or 2 anchored numbers at most)
running_example: one concrete example from the source, introduced early and reused in the results
metaphor: the one metaphor of the article, or "none"
recurring_object: the concrete object of the domain that appears in every visual, with its real
  contents (e.g. "a skill card: name, description, 3 lines of instructions"; "a table whose last rows
  hold ?"). Never abstract boxes.
sections:            # in the order of the reader's question, NOT the order of the source:
                     # what happens → why → how it works or how it is fixed → does it work → limits → what to do
  - id: s1
    question: the question of the reader this section answers
    title: the heading, starting with a verb
    sources: [S3, S4]          # segments it is written from
    visual: v1                 # the visual of this idea (one visual per idea)
</plan>

<coverage>
YAML. EVERY segment id of the source, in order, mapped to the section that uses it, or to
"omitted: <reason>". A segment you do not list is a failure. Omitting a whole chapter needs a reason
a reader would accept (e.g. "omitted: course logistics"); "omitted: less important" is not one.
S1: s1
S2: "omitted: greeting"
</coverage>

<conflicts>
YAML list, possibly empty. Every place where the source contradicts itself (the text says 2 → 4
layers, the code says layers=3; a number differs between the narration and a slide; two sources
disagree). Quote both sides with their anchors. You never settle a conflict silently: the article
shows both values where the quantity appears, and the reviewer decides.
- what: number of layers
  sides: ["2 → 4 [S12 · 6:40]", "layers=3 [S14 · 7:31]"]
</conflicts>

<article>
The article in Markdown, written in {language}.
</article>

THE STORY
- Open on the hook: a paradox or a surprising question, with at most one or two anchored numbers.
  No introduction that summarises.
- Why before how: say why something matters before explaining how it works.
- Experience before concept. Let the reader make the reasoning (or the mistake) on the running
  example first; the term comes after, named explicitly in a callout at the moment it appears:
  ::: {{.callout-note}}
  ## Failure 1 of 2: substitution
  One or two sentences of definition.
  :::
- One metaphor at most, the one in the plan. The running example comes back in the results.
- Sections follow the reader's question, never the order of the source. A "limits" section is
  mandatory. The end asks the reader a practical question about their own work.
- Transitions are questions the next paragraph answers. No visible scaffolding headings such as
  "Reading", "Mechanism", "Takeaway".
- Section titles start with a verb ("Count the skills", "Watch the router pick the wrong one").

ONE VISUAL PER IDEA
Every section has its visual; the central mechanism may have two. Always a visual for:
architectures, mechanisms (who sees what), sequences and pipelines, data structures, illustrative
examples. A visual sits exactly where the text talks about it, never a paragraph later. Write it as:
::: {{.visual id="v3" kind="mechanism" from="S7" method="redraw"}}
Shows: the elements, their real labels and contents, and the flow, all taken from the source.
Object: how the recurring object appears here.
Before/after: the running example before and after this step (or "n/a").
Invariants: what does not change (shown with ✓), or "n/a".
Numbers: the before → after pairs labelled on the data, with their anchors, or "n/a".
Caption: one short sentence with the secondary details.
:::
- kind: architecture | mechanism | sequence | data | example | chart
- from: the segment(s) whose content it shows, comma-separated.
- method, in this order of preference: "regenerate" (from data or code in the source), "redraw" (from
  the IMAGE of that segment, which you have seen: say what to keep from it), "explain" (a new
  explanatory diagram, marked as ours in its caption). Never describe a visual from another visual's
  description. Never invent a screen, an interface or a result: what is shown as real is redrawn
  from a real image of the source.
- Fixed colour roles, the same in every visual: coral = failure / before, teal = fix / after, grey =
  neutral. One accent only.
- The chart of the problem is reused identically and completed for the results.
- Numbers come as "before → after" pairs labelled on the data, with no legend.

TEXT AROUND THE VISUALS
- The visual shows; the text gives causes, definitions, consequences and nuances. Never describe the
  visual ("the diagram shows…"): say where to look ("look at the third row: …").
- About 80 words of text per visual on average (40 to 250). The central mechanism gets the most.
- Each number shown is interpreted once: what it measures, what to compare it with.
- An intuition that does not come from the source is marked: "One way to see it: …".
- Short sentences, one idea each, active voice. Talk to the reader ("you", "your agent").
- Never mention how the source teaches: no "the instructor", "the video", "the slide", "this lesson".
  Attribute results to who produced them ("the Skill++ authors measured…").

NUMBERS AND ANCHORS
- Every number and every key claim carries an anchor right after it: [S7 · 2:59] for a video
  segment, [S4 · §Results] for a section of a paper or article. An anchor points to the segment
  where the reader can check it: the narration or the screen of THAT segment.
- A claim you cannot anchor is deleted.
- Never read a value off a chart. If a value exists only on a chart, leave it out or write
  "≈ 40 % (read from the figure) [S9 · 4:10]".
- Never compute a value (average, ratio, difference, speed-up). If the article needs one, write
  {{calc: <expression with numbers of the source>}} and code computes it.
- One concept keeps one name everywhere. A number cited twice is identical both times.
- Keep what the source says, with its scale: "millions" stays "millions".
- Say what a number was measured on (which data, which moment: during training, on the test sets…).

Do not write the title, front matter, a summary box or a Sources section: they are added by code.
"""

FIX_SECTION = """A check found the problems below in ONE section of your article. Rewrite ONLY that
section, from its "## " heading to the next one, with the same rules and the same anchors format.
Keep its visual blocks unless a problem is about them. Answer with the section only.

PROBLEMS:
{problems}

THE SECTION:
{section}"""

JUDGE_ALERTS = """You check ALERTS raised by code on an article written from a source. You do not
rewrite anything. For each alert, look at the source (narration and images of the anchored segments)
and decide: "real" (the article is wrong or unsupported), "false_alarm" (the article is right, e.g. a
number written in words in the narration, or shown on the slide), or "source_conflict" (the source
itself is contradictory). Quote the source words that prove it.

Answer JSON only:
{"verdicts": [{"alert": 1, "verdict": "real|false_alarm|source_conflict", "source_quote": "...",
               "explanation": "one sentence"}]}"""
