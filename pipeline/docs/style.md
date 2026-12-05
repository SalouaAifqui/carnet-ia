# Writing style of Carnet IA pages

Taken from the video « More Skills, Dumber AI: Why Your AI Agent Gets Worse » (AI Odyssey,
https://www.youtube.com/watch?v=9KsUhAiXqxQ), chosen by Saloua on 2026-12-05 as the model voice.
The rules below are in the WRITE_PAGE prompt (lesson_notes/prompts.py), used as a toolbox (see the
changes at the end).

What the video does, and the rule we take from it:

| In the video | Rule for our pages |
|---|---|
| "A skill is a package of instructions that teaches an AI agent one job, drawing a clean chart, polishing a research paper…" | Open with the idea in one plain sentence, made concrete at once with two or three everyday examples. |
| "Think of the model as the agent's brain." | One analogy when it makes the mechanism click, never one that adds a fact. |
| "As an agent's library grew from 87 skills to 731, its accuracy fell from 92.5% to 36." | Show the stakes early: a tension or a surprise, backed by a precise number. |
| "Nothing crashed. Nobody touched the model." | Short sentences, one idea each; a short sentence after a long one to land the point. |
| "Which one would you pick? You can't tell. Neither can the agent." | Talk to the reader (you, your model); ask the question the next paragraph answers. |
| "Let's play a game. A request comes in…" | Walk through one small concrete scenario before generalising. |
| "The researchers call it substitution." | Name the mechanism with its proper term, then explain it in plain words. |
| "Here's the problem." "Step one…" "Notice what did not change." | Signpost the structure in plain words. |
| "A new study led from the University of Illinois Chicago measured exactly this." | Attribute a result to whoever produced it, never to the material we read. |
| "But there's a catch the headline hides." | End with the limits or the catch, then one practical takeaway. |

## Changes after reading the first pages (2026-12-05)

The first seven pages followed every rule on every page, and it showed. What changed in WRITE_PAGE:

- **A toolbox, not a checklist.** The rules above are used when the page needs them. Headings mix
  statements and questions; a stock phrase ("Think of…", "Notice what did not change", "Here is the
  problem", "Step one…") appears at most once per page.
- **Keep what changes understanding.** Every number, condition, caveat and example that changes what
  the reader understands stays; implementation detail (file names, script options, token ids, row
  numbers, lists of alternative datasets) goes. The page judge (JUDGE_PAGE) counts an illustrative
  detail left out as minor, never critical. The notes judge stays strict.
- **Say who claims what.** Comparisons, benchmark results and verdicts on other approaches are
  attributed, and the maker of the product a claim favours is named as such (`publisher` in
  sources.yaml). A strong claim from a single commercial source gets a word of caution in the catch.
- **The header boxes add, they do not repeat.** "In 30 seconds" gives conclusions, the key concepts
  give definitions, and the introduction sets up the question instead of summarising the page.
- **Only what the reader can see, only numbers that are written.** A page never describes a chart,
  slide or diagram as if the reader could see it ("the tallest bar"), and never gives a value
  estimated from a picture. The code checks reject both, like a sentence that announces a next step.
- **A section reads as one course.** Pages are ordered (ORDER_PAGES), each writer gets the section
  outline, does not redefine what earlier pages cover, links to them, and carries on a shared example.

## Numbers and diagrams (2026-12-05)

After an error on the first rewritten pages: a page said that logits of +1.4 and −1.2 give 0.93
"while +0.9 and −0.4 give 0.21". The numbers were right, but the larger logit of the second pair
belonged to the other class, and the page did not say so.

- **Fewer numbers.** A number appears only if it is a key parameter of the source (batch size,
  number of layers, row limit…) or if understanding depends on it. Otherwise the page stays
  qualitative.
- **Every number says what it measures**, and to which item it belongs when values come as a set
  (class, row, model). The notes do the same for the values of a figure (READ_LESSON).
- **No number computed in the writer's head.** Every number of a page must be written in the
  sources: the code checks reject any other (a probability, a ratio, a difference computed by the
  model).
- **One value per quantity.** Code or configuration is preferred to prose; when sources disagree, one
  value stays in the text and the other goes in a footnote.
- **A control table.** The writer lists every number with what it measures and where it comes from.
  The code checks it, then removes it before publication.
- **Always a diagram** for model architectures, directional mechanisms (attention, masks), pipelines
  and training loops, data structures, and illustrative examples. The writer places a request where
  the diagram goes, and FIGURE_SKETCH draws it. One idea per diagram, 1–2 sentences around it, the
  secondary details in its caption. Bullet lists are kept for enumerations without order or
  spatial structure: prerequisites, references, limits.
