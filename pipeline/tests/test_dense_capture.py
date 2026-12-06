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


def stills(tmp_path, images):
    out = []
    for k, img in enumerate(images):
        path = tmp_path / f"c_{k:05d}.jpg"
        cv2.imwrite(str(path), img)
        out.append((k + 0.5, path))
    return out


def test_a_build_is_kept_once_finished(tmp_path):
    """A training log printed line by line: the image kept is the full log, not the first lines."""
    def log(lines):
        img = np.full((H, W, 3), 250, np.uint8)
        for n in range(lines):
            cv2.putText(img, f"step {100 * n} loss 0.{900 - 60 * n}", (40, 40 + 30 * n),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (20, 20, 20), 2)
        return img
    other = np.full((H, W, 3), 250, np.uint8)
    cv2.putText(other, "Next topic", (150, 180), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (200, 30, 30), 4)
    images = [log(1)] * 4 + [log(n) for n in range(2, 10) for _ in range(2)] + [log(9)] * 3 + [other] * 6
    kept = d.capture(stills(tmp_path, images), len(images), cfg.DEFAULTS, 0.85)
    assert len(kept) == 2
    assert np.array_equal(cv2.imread(str(kept[0]["file"])), cv2.imread(str(stills(tmp_path, [log(9)])[0][1])))


def test_a_long_animation_is_not_one_image(tmp_path):
    """A counter and a moving dot that change every second for 40 s: about one image every 5 s."""
    images = []
    for k in range(40):
        img = np.full((H, W, 3), 12, np.uint8)
        cv2.circle(img, (40 + 14 * k, 120 + (k % 5) * 30), 30, (90, 200, 230), -1)
        cv2.putText(img, f"{k * 3450:,}", (380, 320), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (240, 240, 240), 3)
        images.append(img)
    kept = d.capture(stills(tmp_path, images), 40.0, cfg.DEFAULTS, 0.85)
    assert 6 <= len(kept) <= 10
    assert all(k["end"] - k["start"] <= 10 for k in kept)


def test_no_image_covers_a_slowly_changing_screen_for_long(tmp_path):
    """Dim panels on a dark screen: too faint for the ink test, the raw pixels still change."""
    images = []
    for k in range(60):
        img = np.full((H, W, 3), 30, np.uint8)
        cv2.rectangle(img, (20 + (k // 4) * 30, 40), (80 + (k // 4) * 30, 300), (63, 63, 63), -1)
        images.append(img)
    kept = d.capture(stills(tmp_path, images), 60.0, cfg.DEFAULTS, 0.85, max_hold=20.0)
    assert len(kept) >= 3
    assert all(k["end"] - k["start"] <= 21 for k in kept)
