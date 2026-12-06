"""Step 3 on synthetic videos: keep by default, remove only on proof from the pixels.

No Tesseract or face detector needed: both are replaced, since neither decides anything here.
"""
import json

import cv2
import numpy as np
import pytest

from lesson_notes import config as cfg
from lesson_notes import filter as f

W, H = 640, 360


def dark_page(seed=0):
    """A dark textured background, the same in every image of the video (like the AI Odyssey films)."""
    rng = np.random.default_rng(seed)
    return np.clip(30 + rng.normal(0, 12, (H, W)), 0, 255).astype(np.uint8)


def light_page():
    return np.full((H, W), 250, np.uint8)


def card(img, x, y, w=150, h=90, value=220):
    img = img.copy()
    cv2.rectangle(img, (x, y), (x + w, y + h), int(value), -1)
    cv2.putText(img, f"{x}{y}", (x + 10, y + 50), cv2.FONT_HERSHEY_SIMPLEX, 1, 0 if value > 128 else 255, 2)
    return img


def video(tmp_path, images, seconds=10):
    frames = tmp_path / "frames"
    frames.mkdir()
    rows = []
    for i, img in enumerate(images, 1):
        name = f"frame_{i:04d}.png"
        cv2.imwrite(str(frames / name), img)
        rows.append({"file": name, "start": (i - 1) * seconds, "end": i * seconds, "time": i * seconds - 1})
    (frames / "frames.json").write_text(json.dumps(rows))
    return tmp_path


@pytest.fixture(autouse=True)
def no_ocr_no_faces(monkeypatch):
    monkeypatch.setattr(f, "words", lambda path: [])          # Tesseract reads 0 words on dark slides
    monkeypatch.setattr(f, "face_share", lambda path: 0.0)


def run(folder):
    stats = f.filter_frames(folder, cfg.DEFAULTS)
    return stats, json.loads((folder / "slides" / "slides.json").read_text())


def test_distinct_dark_screens_with_no_words_are_all_kept(tmp_path):
    """The old shortcut '3 OCR words or fewer = contained in the next image' removed them all."""
    page = dark_page()
    images = [card(page, 40 + 50 * (i % 8), 40 + 25 * (i % 5)) for i in range(10)]
    stats, out = run(video(tmp_path, images))
    assert stats["slides"] == 10 and stats["removed"] == 0


def test_build_on_dark_textured_background_is_merged(tmp_path):
    """Measured against the video's median background, a build is recognised despite the texture."""
    page = dark_page()
    other = [card(page, 40 + 70 * i, 230 - 15 * i, w=60, h=60) for i in range(7)]   # 7 distinct screens: median = page
    step1 = card(page, 40, 40)
    step2 = card(step1, 240, 40)
    stats, out = run(video(tmp_path, other + [step1, step2]))
    assert [r["n"] for r in out["removed"]] == [8]
    assert out["segments"][-1]["from_frames"] == [8, 9]
    assert out["segments"][-1]["start"] == 70 and out["background"] == "video median"


def test_reused_card_does_not_make_a_build(tmp_path):
    """A card kept from one screen to the next, the rest replaced: two screens, not a build."""
    page = light_page()
    first = card(card(page, 40, 40), 300, 200, value=60)
    second = card(card(page, 40, 40), 300, 60, value=120)
    stats, out = run(video(tmp_path, [first, second]))
    assert stats["slides"] == 2 and out["removed"] == []


def test_no_cascade(tmp_path):
    """B ⊂ C removes B, but A is never compared with C: A stays even if C also contains it."""
    page = light_page()
    a = card(page, 40, 40)
    b = card(page, 300, 200)                                    # replaces A: not a build of A
    c = card(card(b, 40, 40), 300, 40)                          # completes B, and also shows A's card
    stats, out = run(video(tmp_path, [a, b, c]))
    assert [r["n"] for r in out["removed"]] == [2]
    assert [s["from_frames"] for s in out["segments"]] == [[1], [2, 3]]


def test_build_chain_gives_all_its_time_to_the_last_image(tmp_path):
    page = light_page()
    s1 = card(page, 40, 40)
    s2 = card(s1, 240, 40)
    s3 = card(s2, 440, 40)
    stats, out = run(video(tmp_path, [s1, s2, s3]))
    assert out["segments"] == [{"index": 1, "kind": "slide", "start": 0, "end": 30, "from_frames": [1, 2, 3],
                                "words": 0, "image": "slide_001.png"}]


def test_duplicates_are_removed(tmp_path):
    page = light_page()
    a = card(page, 40, 40)
    stats, out = run(video(tmp_path, [a, a.copy(), card(page, 300, 200)]))
    assert stats["slides"] == 2 and "duplicate" in out["removed"][0]["reason"]


def test_long_merge_raises_an_alert(tmp_path):
    page = light_page()
    s1 = card(page, 40, 40)
    s2 = card(s1, 240, 40)
    stats, out = run(video(tmp_path, [s1, s2], seconds=40))
    assert len(out["alerts"]) == 1 and "80 s" in out["alerts"][0]


def test_ocr_inverts_dark_slides_and_doubles_their_size():
    from PIL import Image
    dark = Image.fromarray(np.full((50, 80), 20, np.uint8))
    ready = f.ocr_ready(dark)
    assert ready.size == (160, 100) and np.asarray(ready).mean() > 200


def test_texture_alone_would_hide_the_build(tmp_path, monkeypatch):
    """Control: without the video's median (too few images), the texture counts as content."""
    monkeypatch.setitem(cfg.DEFAULTS, "background_min_frames", 100)
    page = dark_page()
    step1 = card(page, 40, 40)
    stats, out = run(video(tmp_path, [step1, card(step1, 240, 40)]))
    assert out["background"] == "per image"
