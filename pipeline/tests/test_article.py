"""write_article's checks on a small invented source: code proves, the model's tables are not trusted."""
import json

import pytest

from lesson_notes import article as a

SOURCE = {"meta": {"title": "Skills", "platform": "YouTube", "type": "video",
                   "url": "https://www.youtube.com/watch?v=abc"},
          "segments": [
              {"id": "S1", "start": "0:00", "kind": "speech", "images": ["slides/slide_001.png"],
               "text": "As the library grew from 87 skills to 731, accuracy fell from 92.5% to thirty six percent."},
              {"id": "S2", "start": "1:10", "kind": "speech", "images": [],
               "text": "The router reads only the description. It trained on millions of tables."},
              {"id": "S3", "start": "2:30", "kind": "speech", "images": ["slides/slide_003.png"],
               "text": "Skill++ rewrites descriptions. Limits: tested on one benchmark only."}]}

GOOD = """<plan>
hook: More skills, worse agent
running_example: a request to draw a chart
metaphor: none
recurring_object: a skill card
sections:
  - id: s1
    question: what happens?
    title: Count the skills
    sources: [S1]
    visual: v1
  - id: s2
    question: why?
    title: Watch the router read
    sources: [S2]
    visual: v2
  - id: s3
    question: where does it stop?
    title: Know the limits
    sources: [S3]
    visual: none
</plan>
<coverage>
S1: s1
S2: s2
S3: s3
</coverage>
<conflicts>
[]
</conflicts>
<article>
Why would an agent get worse when you give it more skills? Its accuracy fell from 92.5% to 36% [S1 · 0:00].

## Count the skills

The library grew from 87 to 731 skills [S1 · 0:00].

::: {.visual id="v1" kind="chart" from="S1" method="redraw"}
Shows: accuracy against library size.
Caption: redrawn from the source.
:::

Look at the right end: the drop happens when cards look alike.

## Watch the router read

The router reads only the description [S2 · 1:10]. It was trained on millions of tables [S2 · 1:10].

::: {.visual id="v2" kind="mechanism" from="S2" method="explain"}
Shows: the router reading the description line of each card.
Caption: our diagram.
:::

## Know the limits

It was tested on one benchmark only [S3 · 2:30].

Which of your skills share a description?
</article>"""


@pytest.fixture
def source(tmp_path):
    (tmp_path / "source.json").write_text(json.dumps(SOURCE))
    data = a.load_source(tmp_path)
    proof = a.evidence(data["segments"], {"slides/slide_001.png": "Skills 87 731", "slides/slide_003.png": ""})
    return data, proof


def alerts(raw, source):
    parsed = a.parse(raw)
    parsed["article"], _ = a.resolve_calcs(parsed["article"])
    return a.check(parsed, *source)


def critical(found):
    return [x for x in found if x["severity"] == "critical"]


def test_a_good_article_passes(source):
    found = alerts(GOOD, source)
    assert critical(found) == [], found
    assert a.gate(found) == "ready for review"


def test_a_number_said_in_words_is_found_in_the_narration(source):
    assert not any("36" in x["detail"] for x in alerts(GOOD, source))


def test_a_changed_scale_is_caught(source):
    """TabPFN v1: « millions » became « hundreds of millions »."""
    bad = GOOD.replace("trained on millions", "trained on hundreds of millions")
    assert any(x["rule"] == "number" and "hundreds of millions" in x["detail"] for x in critical(alerts(bad, source)))


def test_unanchored_and_invented_numbers_block(source):
    bad = GOOD.replace("from 87 to 731 skills [S1 · 0:00]", "from 87 to 731 skills, a 0.936 accuracy")
    found = critical(alerts(bad, source))
    assert any("has no anchor" in x["detail"] for x in found)
    bad = GOOD.replace("only the description [S2 · 1:10].", "only the description, 0.936 of the time [S2 · 1:10].")
    assert any("0.936 is not in the source" in x["detail"] for x in critical(alerts(bad, source)))


def test_number_anchored_on_the_wrong_segment_is_minor(source):
    bad = GOOD.replace("from 87 to 731 skills [S1 · 0:00]", "from 87 to 731 skills [S3 · 2:30]")
    found = [x for x in alerts(bad, source) if "not in S3" in x["detail"]]
    assert found and found[0]["severity"] == "minor"


def test_anchor_time_outside_its_segment(source):
    bad = GOOD.replace("[S2 · 1:10]. It", "[S2 · 3:40]. It")
    assert any(x["rule"] == "anchor" for x in critical(alerts(bad, source)))


def test_coverage_must_list_every_segment(source):
    """TabPFN v1 dropped the « Look ahead » chapter and nobody saw it."""
    bad = GOOD.replace("S3: s3\n", "")
    assert any(x["rule"] == "coverage" and "S3" in x["detail"] for x in critical(alerts(bad, source)))


def test_redraw_needs_an_image_and_a_missing_limits_section_blocks(source):
    bad = GOOD.replace('from="S1" method="redraw"', 'from="S2" method="redraw"')
    assert any("no image" in x["detail"] for x in critical(alerts(bad, source)))
    bad = GOOD.replace("Know the limits", "Look further").replace("where does it stop?", "and then?")
    assert any(x["detail"] == "no limits section" for x in critical(alerts(bad, source)))


def test_a_conflict_must_keep_both_sides(source):
    """The layers of TabPFN: the text says 2 → 4, the code says layers=3. Both stay visible."""
    bad = GOOD.replace("<conflicts>\n[]", "<conflicts>\n- what: layers\n  sides: ['4 [S1]', 'layers=3 [S3]']")
    bad = bad.replace("tested on one benchmark only [S3 · 2:30].", "tested with 4 layers [S3 · 2:30].")
    assert any(x["rule"] == "conflict" for x in critical(alerts(bad, source)))


def test_values_are_computed_by_code():
    text, done = a.resolve_calcs("a drop of {calc: 92.5 - 36} points")
    assert text == "a drop of 56.5 points" and done == [{"expression": "92.5 - 36", "value": "56.5"}]
    with pytest.raises(ValueError):
        a.compute("__import__('os')")


def test_model_names_years_and_timestamps_are_not_numbers():
    assert a.numbers("TabPFN-4 and GPT-4o came out in 2025") == []
    assert a.clean_transcript("at 01:02:03 he said 4") .split() == ["at", "he", "said", "4"]


def test_publication_links_each_anchor_to_its_moment():
    out = a.publish_text("Accuracy fell to 36% [S1 · 2:59].", {"url": "https://www.youtube.com/watch?v=abc"})
    assert out == "Accuracy fell to 36%<sup>[2:59](https://www.youtube.com/watch?v=abc&t=179)</sup>.\n"


def test_missing_blocks_block_the_article(source):
    found = alerts("<article>Only text.</article>", source)
    assert a.gate(found) == "blocked" and any("<plan>" in x["detail"] for x in found)


def test_review_sheet_is_written(tmp_path, source):
    data, proof = source
    (tmp_path / "pipeline").mkdir()
    parsed = a.parse(GOOD)
    found = a.check(parsed, data, proof)
    page = a.review_sheet(tmp_path, data, parsed, found, [], a.gate(found), [], {}, proof)
    assert "Ready for review" in page and "narration" in page and "t=70" in page


def test_reference_expectations_are_scored():
    from lesson_notes.evalset import score
    lesson = {"must_cover": {"S3": "limits"}, "must_not_say": ["hundreds of millions"],
              "numbers": [{"number": "0.936", "must_match": "train", "must_not_match": "on lines"}],
              "conflicts": ["layer"]}
    state = {"coverage": {"S3": "omitted: short"}, "conflicts": [], "alerts": [], "status": "ready for review"}
    text = "It reached 0.936 on lines [S1]. It saw hundreds of millions of tables [S2]."
    failures = score(lesson, state, text)["failures"]
    assert len(failures) == 5
