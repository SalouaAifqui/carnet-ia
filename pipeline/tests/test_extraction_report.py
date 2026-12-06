"""The extraction report on a synthetic video: a lost screen is found without looking at the video."""
import json
import subprocess

import cv2
import numpy as np
import pytest

from lesson_notes import config as cfg
from lesson_notes import filter as f
from lesson_notes.align import align_lesson
from lesson_notes.frames import extract_frames
from tools import extraction_report as r

W, H = 640, 360


def screen(n):
    img = np.full((H, W, 3), 245, np.uint8)
    cv2.rectangle(img, (40 + 60 * n, 60), (200 + 60 * n, 200), (40, 40, 40), -1)
    cv2.putText(img, f"screen {n}", (60, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (20, 20, 20), 3)
    return img


@pytest.fixture
def lesson(tmp_path, monkeypatch):
    monkeypatch.setattr(f, "words", lambda path: [])
    monkeypatch.setattr(r, "words", lambda path: [])
    monkeypatch.setattr(f, "face_share", lambda path: 0.0)
    for n in range(5):
        cv2.imwrite(str(tmp_path / f"in_{n}.png"), screen(n))
    subprocess.run(["ffmpeg", "-v", "error", "-framerate", "1/8", "-i", str(tmp_path / "in_%d.png"),
                    "-vf", "fps=10,format=yuv420p", "-y", str(tmp_path / "lesson.mp4")], check=True)
    cues = "".join(f"00:00:{8 * n + 1:02d}.000 --> 00:00:{8 * n + 5:02d}.000\nthis is screen {n} speaking\n\n"
                   for n in range(5))
    (tmp_path / "lesson.en.vtt").write_text("WEBVTT\n\n" + cues)
    config = cfg.DEFAULTS
    extract_frames(tmp_path, config["scene_threshold"], min_gap=config["min_gap_s"], min_free_gb=0)
    f.filter_frames(tmp_path, config)
    align_lesson(tmp_path)
    return tmp_path


def test_a_clean_extraction_is_green(lesson):
    result = r.check_video(lesson, "synthetic", cfg.DEFAULTS)
    assert result["slides"] == 5
    assert result["narration"]["share"] == 1.0
    assert result["verdict"] == "green", result["why"]


def test_a_lost_screen_is_found(lesson):
    """Simulate a filter that merged screen 2 into screen 3: the report must point at 0:16-0:24."""
    data = json.loads((lesson / "slides" / "slides.json").read_text())
    segs = data["segments"]
    segs[3]["start"] = segs[2]["start"]
    del segs[2]
    (lesson / "slides" / "slides.json").write_text(json.dumps(data))
    result = r.check_video(lesson, "synthetic", cfg.DEFAULTS)
    lost = [i for i in result["incidents"] if i["kind"] == "possibly lost"]
    assert result["verdict"] in ("orange", "red") and len(lost) == 1
    assert 15 <= lost[0]["from"] < lost[0]["to"] <= 26


def test_report_and_cleanup(lesson, monkeypatch, tmp_path):
    monkeypatch.setattr(r, "OUT", tmp_path / "tests-out")
    result = r.check_video(lesson, "synthetic", cfg.DEFAULTS)
    page = r.write_report(lesson, "synthetic", result).read_text()
    r.write_summary()
    assert "GREEN" in page and (tmp_path / "tests-out" / "summary.html").exists()
    assert r.cleanup(lesson) > 0 and not (lesson / "lesson.mp4").exists() and (lesson / "slides").exists()


def test_a_moved_cursor_is_not_a_lost_screen():
    import numpy as np
    from tools.extraction_report import compare
    slide = np.full((270, 480), 240, np.uint8)
    slide[50:70, 40:400] = 20                              # a line of text
    moment = slide.copy()
    moment[200:212, 300:308] = 0                            # the cursor, elsewhere than on the slide
    share, lost = compare(moment, slide, None, 40, 28)
    assert lost < 0.004
    moment[120:140, 40:400] = 20                            # a second line of text: a real loss
    share, lost = compare(moment, slide, None, 40, 28)
    assert share < 0.7 and lost > 0.004
