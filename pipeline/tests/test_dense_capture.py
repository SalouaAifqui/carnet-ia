"""Dense capture on a synthetic animated video: screens joined by fades, which step 2 does not cut."""
import json
import subprocess

import cv2
import numpy as np
import pytest

from lesson_notes import config as cfg
from lesson_notes import filter as f
from tools import dense_capture as d
from tools import extraction_report as r

W, H = 640, 360


def screen(n):
    img = np.full((H, W, 3), 15, np.uint8)
    cv2.circle(img, (120 + 90 * n, 150), 50, (230, 200, 90), -1)
    cv2.putText(img, f"idea {n}", (60 + 40 * n, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (240, 240, 240), 3)
    return img


@pytest.fixture
def animated(tmp_path, monkeypatch):
    monkeypatch.setattr(r, "words", lambda path: [])
    frames = tmp_path / "raw"
    frames.mkdir()
    k = 0
    for n in range(5):                                  # 6 s still, then a 2 s cross-fade to the next screen
        for _ in range(60):
            cv2.imwrite(str(frames / f"{k:05d}.png"), screen(n)); k += 1
        if n < 4:
            for a in np.linspace(0, 1, 20):
                cv2.imwrite(str(frames / f"{k:05d}.png"), cv2.addWeighted(screen(n), 1 - a, screen(n + 1), a, 0)); k += 1
    subprocess.run(["ffmpeg", "-v", "error", "-framerate", "10", "-i", str(frames / "%05d.png"),
                    "-pix_fmt", "yuv420p", "-y", str(tmp_path / "lesson.mp4")], check=True)
    (tmp_path / "lesson.en.vtt").write_text("WEBVTT\n\n" + "".join(
        f"00:00:{8 * n + 1:02d}.000 --> 00:00:{8 * n + 5:02d}.000\nidea {n} explained\n\n" for n in range(5)))
    return tmp_path


def test_every_screen_of_a_fading_video_is_kept(animated, tmp_path):
    cands = d.candidates(animated / "lesson.mp4", 1.0, tmp_path / "c")
    kept = d.capture(cands, 38.0, cfg.DEFAULTS, 0.85)
    assert len(kept) == 5                               # the 5 screens, not the middle of the fades
    out = tmp_path / "out"
    d.build(animated, out, kept)
    r.SETTINGS.update(sample_s=1.5, min_samples=2)
    result = r.check_video(out, "fades", cfg.DEFAULTS)
    assert not [i for i in result["incidents"] if i["kind"] == "possibly lost"], result["why"]
    assert result["narration"]["share"] == 1.0
    r.SETTINGS.update(sample_s=2.0, min_samples=1)


def test_step_2_alone_misses_the_fades(animated):
    """The reason for this experiment: ffmpeg's scene cut sees no abrupt change in a fade."""
    from lesson_notes.frames import extract_frames
    c = cfg.DEFAULTS
    found = extract_frames(animated, c["scene_threshold"], min_gap=c["min_gap_s"], min_free_gb=0)
    assert found["count"] < 5
