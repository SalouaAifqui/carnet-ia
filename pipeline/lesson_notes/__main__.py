"""python -m lesson_notes run --m3u8 URL --name 01-introduction --course tabular-foundation-models

Built one step at a time. Steps: 1 download, 2 images at scene changes, 3 one image per slide, 4 transcript attached to each image
(all free), 5 notes written by a model (paid, separate command: python -m lesson_notes notes …).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from . import config as cfg
from .course import list_lessons
from .download import StepError, download, find_in_page
from .filter import filter_frames
from .frames import DiskFull, extract_frames
from .align import align_lesson
from .llm import write_notes


def main() -> None:
    parser = argparse.ArgumentParser(prog="lesson_notes", description="Lesson video → faithful study notes.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Run the pipeline for one lesson.")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--lesson-url", help="The lesson page: its stream and subtitles are found in it.")
    source.add_argument("--m3u8", help="Stream URL, copied from the browser's Network tab.")
    run.add_argument("--name", required=True, help="Lesson folder name, e.g. 01-introduction.")
    run.add_argument("--course", required=True, help="Course folder name.")
    run.add_argument("--browser", help="Use this browser's cookies (only for streams that need a login).")
    run.add_argument("--force", action="store_true", help="Download again even if the files exist.")
    run.add_argument("--until", type=int, default=4, help="Last step to run (default: 4).")
    whole = sub.add_parser("course", help="Run the pipeline for every lesson of a course.")
    whole.add_argument("--course-url", required=True, help="The course page, e.g. https://learn.deeplearning.ai/courses/<course>")
    whole.add_argument("--only", help="Lesson numbers to run, e.g. 2,3 (default: all).")
    whole.add_argument("--force", action="store_true", help="Download again even if the files exist.")
    whole.add_argument("--until", type=int, default=4, help="Last step to run (default: 4).")
    notes = sub.add_parser("notes", help="Step 5: write the notes of one lesson with one or more models.")
    notes.add_argument("--course", required=True, help="Course folder name.")
    notes.add_argument("--name", required=True, help="Lesson folder name, e.g. 02-what-are-tabular-foundation-models.")
    notes.add_argument("--models", default="claude",
                       help="Providers, e.g. claude (Haiku 5.5), deepseek,openai, or claude:claude-sonnet-5-5.")
    notes.add_argument("--dry-run", action="store_true", help="Show what would be sent, call nothing.")
    args = parser.parse_args()
    config = cfg.load()

    if args.command == "notes":
        folder = cfg.lesson_dir(config, args.course, args.name)
        if not (folder / "segments.json").exists():
            sys.exit("Run steps 1-4 first (segments.json is missing).")
        write_notes(folder, config, args.models.split(","), args.dry_run)
        return

    if args.command == "course":
        course, lessons = list_lessons(args.course_url)
        wanted = {int(n) for n in args.only.split(",")} if args.only else None
        done, skipped = 0, []
        for lesson in lessons:
            if wanted and lesson["number"] not in wanted:
                continue
            print(f"\n[{lesson['number']}/{len(lessons)}] {lesson['name']}")
            try:
                links = find_in_page(lesson["url"])
            except StepError:
                print("  no video in this lesson (lab, quiz or reading): skipped")
                skipped.append(lesson["name"])
                continue
            ok = run_lesson(config, course, lesson["name"], links, lesson["url"], None, args.force, args.until)
            done += ok
            if not ok:
                skipped.append(lesson["name"])
        print(f"\nCourse {course}: {done} lesson(s) ready, {len(skipped)} skipped"
              + (f" ({', '.join(skipped)})" if skipped else ""))
        return

    links = find_in_page(args.lesson_url) if args.lesson_url else {"m3u8": args.m3u8}
    if not run_lesson(config, args.course, args.name, links, args.lesson_url or "m3u8", args.browser, args.force,
                      args.until):
        sys.exit(1)


def run_lesson(config: dict, course: str, name: str, links: dict, source: str, browser, force: bool,
               until: int = 4) -> bool:
    """Step 1 for one lesson. Returns False if it failed (the message is printed)."""
    folder = cfg.lesson_dir(config, course, name)
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}

    if manifest.get("download") and (folder / "lesson.mp4").exists() and not force:
        print("Step 1 already done (use --force to download again).")
    else:
        print("Step 1: downloading the video and the subtitles…")
        try:
            manifest["download"] = download(links["m3u8"], folder, browser, config["subtitle_langs"],
                                            links.get("subtitles"), links.get("chapters"))
            manifest["download"]["source"] = source
        except StepError as error:
            print(f"Step 1 failed: {error}")
            return False
        manifest["download"]["at"] = datetime.now().isoformat(timespec="seconds")
        manifest_path.write_text(json.dumps(manifest, indent=2))

    d = manifest["download"]
    print(f"✓ {folder}\n  lesson.mp4: {d['duration_s'] / 60:.1f} min, {d['width']}x{d['height']}, "
          f"{d['video_bytes'] / 1e6:.0f} MB\n  lesson.en.vtt: {d['subtitle_cues']} subtitle lines")
    if d.get("chapters"):
        print("  chapters: " + " | ".join(d["chapters"]))

    if until >= 2:
        threshold = config["scene_threshold"]
        done = manifest.get("frames", {})
        if done.get("threshold") == threshold and done.get("min_gap_s") == config["min_gap_s"] \
                and (folder / "frames" / "frames.json").exists():
            print(f"Step 2 already done ({done['count']} images, threshold {threshold}).")
        else:
            print(f"Step 2: one image per change of shot (threshold {threshold})…")
            try:
                manifest["frames"] = extract_frames(folder, threshold, min_gap=config["min_gap_s"],
                                                    max_frames=config["max_frames"],
                                                    min_free_gb=config["min_free_gb"])
            except DiskFull as error:
                sys.exit(f"Step 2 stopped: {error}")
            except RuntimeError as error:
                print(f"Step 2 failed: {error}")
                return False
            manifest_path.write_text(json.dumps(manifest, indent=2))
        f = manifest["frames"]
        print(f"✓ frames/: {f.get('raw_changes', f['count'])} changes of picture → {f['count']} images, {f['bytes'] / 1e6:.0f} MB — open frames/index.html to look at them")

    if until >= 3:
        print("Step 3: one image per slide (duplicates, builds and the instructor on camera removed)…")
        manifest["slides"] = filter_frames(folder, config)
        manifest_path.write_text(json.dumps(manifest, indent=2))
        s = manifest["slides"]
        print(f"✓ slides/: {s['frames']} images → {s['slides']} slides, {s['speaker_segments']} segment(s) on camera, "
              f"{s['removed']} removed — open slides/index.html to check")

    if until >= 4:
        print("Step 4: attaching what the instructor says to each image…")
        manifest["segments"] = align_lesson(folder)
        manifest_path.write_text(json.dumps(manifest, indent=2))
        a = manifest["segments"]
        print(f"✓ segments.json: {a['segments']} segments, {a['images']} images, {a['words']} words of transcript "
              "— open segments.html to check")
    return True


if __name__ == "__main__":
    main()
