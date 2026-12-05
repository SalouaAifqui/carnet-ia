"""Step 5 (paid): one call per lesson and per model. Every slide is sent as an image, followed by
what the instructor says while it is shown. Writes notes/<provider>.md and notes/runs.json.

Keys are read from the environment (DEEPSEEK_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY), or from
the .env file next to the project folder. They are never written anywhere.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from .config import ROOT
from .frames import chapters, mmss
from .prompts import READ_LESSON

KEYS = {"deepseek": "DEEPSEEK_API_KEY", "openai": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY"}


def key(provider: str) -> str | None:
    name = KEYS[provider]
    if os.environ.get(name):
        return os.environ[name]
    for env in (ROOT / ".env", ROOT.parent / ".env"):
        if env.exists():
            for line in env.read_text().splitlines():
                if line.startswith(name + "="):
                    return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def image_b64(path: Path, max_width: int) -> str:
    image = Image.open(path).convert("RGB")
    if image.width > max_width:
        image = image.resize((max_width, round(image.height * max_width / image.width)), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return base64.b64encode(buffer.getvalue()).decode()


def parts(folder: Path, max_width: int) -> list[tuple[str, str]]:
    """The lesson as ("text", …) and ("image", base64) parts, in order."""
    segments = json.loads((folder / "segments.json").read_text())
    titles = [t for _, t in chapters(folder)]
    out = [("text", f"Lesson: {folder.name}" + (f"\nChapters: {' | '.join(titles)}" if titles else ""))]
    for s in segments:
        label = f"[S{s['index']} – {mmss(s['start'])}]"
        if s["image"]:
            out.append(("text", f"{label} Screen:"))
            out.append(("image", image_b64(folder / s["image"], max_width)))
        else:
            out.append(("text", f"{label} (instructor on camera, no screen)"))
        out.append(("text", f"Instructor: {s['transcript'] or '(nothing said)'}"))
    return out


def parts_from_source(folder: Path, max_width: int) -> list[tuple[str, str]]:
    """source.json (any kind of source) as ("text", …) and ("image", base64) parts, in order."""
    data = json.loads((folder / "source.json").read_text())
    meta, segments = data["meta"], data["segments"]
    head = f"Source: {meta['title']} ({meta['platform']}, {meta['type']})"
    if meta.get("course"):
        head += f"\nCourse: {meta['course']}, lesson: {meta['lesson']}"
    titles = list(dict.fromkeys(s["title"] for s in segments if s.get("title")))
    if titles and meta["type"] != "article":
        head += "\nChapters: " + " | ".join(titles)
    out = [("text", head)]
    for s in segments:
        label = f"[{s['id']}" + (f" – {s['start']}]" if s.get("start") else "]")
        if s.get("title") and meta["type"] == "article":
            label += f" Section: {s['title']}"
        if s["kind"] == "speech":
            out.append(("text", label + (" Screen:" if s["images"] else " (instructor on camera, no screen)")))
        else:
            out.append(("text", label + (" Figures:" if s["images"] else "")))
        for image in s["images"]:
            out.append(("image", image_b64(folder / image, max_width)))
        if s["kind"] == "speech":
            out.append(("text", f"Instructor: {s['text'] or '(nothing said)'}"))
        else:
            out.append(("text", s["text"]))
    return out


def _post(url: str, body: dict, headers: dict) -> dict:
    """POST with up to 3 retries on rate limits, server errors and timeouts."""
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    for attempt in range(4):
        try:
            return json.load(urllib.request.urlopen(request, timeout=300))
        except urllib.error.HTTPError as error:
            detail = error.read()[:400].decode(errors="replace")
            if error.code in (429, 500, 502, 503, 529) and attempt < 3:
                time.sleep(10 * 2 ** attempt)
                continue
            raise RuntimeError(f"HTTP {error.code}: {detail}") from None
        except (TimeoutError, urllib.error.URLError) as error:
            if attempt < 3:
                time.sleep(10 * 2 ** attempt)
                continue
            raise RuntimeError(f"network: {error}") from None


def _openai_style(url: str, model: str, api_key: str, content: list, token_field: str,
                  system: str) -> tuple[str, dict]:
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": [
                    {"type": "text", "text": v} if k == "text" else
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + v, "detail": "high"}}
                    for k, v in content]}]
    r = _post(url, {"model": model, "messages": messages, token_field: 32000}, {"Authorization": "Bearer " + api_key})
    return r["choices"][0]["message"]["content"], r["usage"]


def call_batch_many(model: str, api_key: str, requests: dict, system: str, effort: str | None = None,
                    max_tokens: int = 32000, poll_s: int = 30) -> dict:
    """Several Claude requests in one Message Batch (half price, answers within minutes).
    requests: {custom_id: content parts} → {custom_id: (text, usage) or RuntimeError}."""
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}

    def params(content):
        blocks = [{"type": "text", "text": v} if k == "text" else
                  {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": v}}
                  for k, v in content]
        return {"model": model, "max_tokens": max_tokens, "system": system,
                "messages": [{"role": "user", "content": blocks}],
                **({"output_config": {"effort": effort}} if effort else {})}
    body = {"requests": [{"custom_id": cid, "params": params(c)} for cid, c in requests.items()]}
    # a batch already sent for exactly these requests is reused, never paid twice (output/runs/batches.json)
    registry = ROOT / "output" / "runs" / "batches.json"
    known = json.loads(registry.read_text()) if registry.exists() else {}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    if digest in known:
        batch = {"id": known[digest]}
        print(f"  batch {batch['id']} already sent for these requests: reusing it", flush=True)
    else:
        batch = _post("https://api.anthropic.com/v1/messages/batches", body, headers)
        known[digest] = batch["id"]
        registry.write_text(json.dumps(known, indent=1))
        print(f"  batch {batch['id']} sent ({len(requests)} requests), waiting…", flush=True)
    while batch.get("processing_status") != "ended":
        time.sleep(poll_s)
        request = urllib.request.Request(f"https://api.anthropic.com/v1/messages/batches/{batch['id']}", headers=headers)
        try:
            batch = json.load(urllib.request.urlopen(request, timeout=60))
        except (TimeoutError, urllib.error.URLError, ConnectionError):
            continue                                    # a slow status check is not a failure: ask again
    request = urllib.request.Request(batch["results_url"], headers=headers)
    out = {}
    for line in urllib.request.urlopen(request, timeout=300).read().decode().splitlines():
        row = json.loads(line)
        result = row["result"]
        if result["type"] != "succeeded":
            out[row["custom_id"]] = RuntimeError(f"batch request {result['type']}: {json.dumps(result)[:300]}")
            continue
        message = result["message"]
        if message.get("stop_reason") in ("refusal", "max_tokens"):
            out[row["custom_id"]] = RuntimeError(f"answer stopped: {message.get('stop_reason')}")
            continue
        out[row["custom_id"]] = ("".join(b.get("text", "") for b in message["content"]),
                                 {**message["usage"], "batch": True})
    return out


def call_batch(model: str, api_key: str, content: list, system: str, effort: str | None = None,
               max_tokens: int = 64000) -> tuple[str, dict]:
    result = call_batch_many(model, api_key, {"one": content}, system, effort, max_tokens)["one"]
    if isinstance(result, Exception):
        raise result
    return result


def cost(provider: str, model: str, usage: dict, prices: dict, at: datetime) -> float | None:
    """Price of one call in USD, from the token counts the provider returns."""
    if model not in prices:
        return None
    tokens_in = usage.get("prompt_tokens", usage.get("input_tokens", 0))
    tokens_out = usage.get("completion_tokens", usage.get("output_tokens", 0))
    price_in, price_out = prices[model]
    if provider == "deepseek":
        utc = at.astimezone(timezone.utc)
        peak = utc.weekday() < 5 and (1 <= utc.hour < 4 or 6 <= utc.hour < 10)
        price_in, price_out = (price_in, price_out) if peak else (price_in / 2, price_out / 2)
    total = (tokens_in * price_in + tokens_out * price_out) / 1e6
    return round(total / 2 if usage.get("batch") else total, 4)              # batch: half price


def call(provider: str, model: str, api_key: str, content: list, system: str = READ_LESSON,
         effort: str | None = None) -> tuple[str, dict]:
    if provider == "deepseek":
        return _openai_style("https://api.deepseek.com/chat/completions", model, api_key, content, "max_tokens", system)
    if provider == "openai":
        return _openai_style("https://api.openai.com/v1/chat/completions", model, api_key, content,
                             "max_completion_tokens", system)
    blocks = [{"type": "text", "text": v} if k == "text" else
              {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": v}}
              for k, v in content]
    r = _post("https://api.anthropic.com/v1/messages",
              {"model": model, "max_tokens": 32000, "system": system,
               "messages": [{"role": "user", "content": blocks}],
               **({"output_config": {"effort": effort}} if effort else {}),
               **({} if "haiku" in model else {"fallbacks": "default"})},   # Haiku has no server-side fallback
              {"x-api-key": api_key, "anthropic-version": "2023-06-01",
               **({} if "haiku" in model else {"anthropic-beta": "server-side-fallback-2026-07-01"})})
    if r.get("stop_reason") == "refusal":
        raise RuntimeError(f"refused: {r.get('stop_details')}")
    if r.get("stop_reason") == "max_tokens":
        print("  warning: the answer was cut (max_tokens reached)")
    return "".join(b.get("text", "") for b in r["content"]), r["usage"]


def write_notes(folder: Path, config: dict, providers: list[str], dry_run: bool = False) -> list[dict]:
    content = parts(folder, config["image_max_width"])
    images = sum(k == "image" for k, _ in content)
    words = sum(len(v.split()) for k, v in content if k == "text")
    print(f"  input: {images} images + {words} words of transcript")
    if dry_run:
        return []
    out = folder / "notes"
    out.mkdir(exist_ok=True)
    runs_path = out / "runs.json"
    runs = json.loads(runs_path.read_text()) if runs_path.exists() else []
    results = []
    for choice in providers:                      # "claude", or "claude:claude-haiku-5-5" for another model
        provider, _, model = choice.partition(":")
        model = model or config["models"][provider]
        name = model                              # one file per model: notes/claude-haiku-5-5.md
        api_key = key(provider)
        if not api_key:
            print(f"  {provider}: no {KEYS[provider]} found, skipped")
            continue
        print(f"  {provider} ({model})…", flush=True)
        start = time.time()
        try:
            text, usage = call(provider, model, api_key, content)
        except Exception as error:  # one model failing must not stop the others
            print(f"  {provider}: failed — {error}")
            continue
        now = datetime.now().astimezone()
        run = {"provider": provider, "model": model, "at": now.isoformat(timespec="seconds"),
               "seconds": round(time.time() - start), "usage": usage, "file": f"notes/{name}.md",
               "cost_usd": cost(provider, model, usage, config["prices"], now)}
        (out / f"{name}.md").write_text(f"<!-- {model} · {run['at']} -->\n\n{text}\n")
        runs.append(run)
        results.append(run)
        print(f"  ✓ notes/{name}.md · {run['seconds']} s · ${run['cost_usd']} "
              f"({usage.get('prompt_tokens', usage.get('input_tokens'))} tokens in, "
              f"{usage.get('completion_tokens', usage.get('output_tokens'))} out)")
    runs_path.write_text(json.dumps(runs, indent=2))
    return results
