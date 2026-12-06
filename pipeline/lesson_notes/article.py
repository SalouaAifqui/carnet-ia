"""write_article → check → review sheet (pipeline v5), for one source folder (source.json + images).

    python -m lesson_notes.article output/<course>/<lesson>            # write, check, review sheet
    python -m lesson_notes.article output/<course>/<lesson> --check    # check again, no model call
    python -m lesson_notes.article output/<course>/<lesson> --judge    # + an LLM judge on the alerts only
    python -m lesson_notes.article output/<course>/<lesson> --fix      # rewrite only the sections with
                                                                       #   critical alerts, then check again

How it is made robust (the method of « Made by AI. Almost. », AI Odyssey):
- one model reads the WHOLE source (narration and images) and writes a plan, a coverage table and the
  conflicts of the source before the article: decisions are visible before the text;
- proof, not reports: code checks every anchor, number, coverage line and visual; the model's own
  tables are verified, never trusted. An LLM judge only looks at what code flagged;
- if one critical rule fails, nothing ships: the sheet says BLOCKED and publish refuses the article;
- a section that fails is rewritten alone (like a voice block regenerated, never cut inside a take);
- every correction Saloua writes in pipeline/rules/corrections.md is read before the next article.

Files written in <folder>/pipeline/: article.raw.md (the model's answer), article.md (the article,
values computed), article.json (plan, coverage, conflicts, alerts, cost), review.html (the sheet).
"""
from __future__ import annotations

import argparse
import ast
import html
import json
import operator
import re
from datetime import datetime
from pathlib import Path

import yaml

from . import config as cfg
from .article_prompts import FIX_SECTION, JUDGE_ALERTS, WRITE_ARTICLE
from .judges import parse_json

CONFIG = cfg.load()
RULES = cfg.ROOT / "rules" / "corrections.md"

KINDS = {"architecture", "mechanism", "sequence", "data", "example", "chart"}
METHODS = {"regenerate", "redraw", "explain"}
ANCHOR = re.compile(r"\[(S\d+)(?:\s*[·•]\s*([^\]]+))?\]")
VISUAL = re.compile(r"^:::\s*\{\.visual([^}]*)\}\s*\n(.*?)\n:::\s*$", re.S | re.M)
CALC = re.compile(r"\{calc:\s*([^}]+)\}")
NUMBER = re.compile(r"(?<![\w.\-/:])[-−+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|(?<![\w.\-/:])[-−+]?\d+(?:\.\d+)?%?(?![\w:])")
FROM_FIGURE = re.compile(r"read (?:off|from) the (?:figure|chart|plot)|lu sur la figure", re.I)
SCALE = re.compile(r"\b(?:hundreds? of |tens of |a few )?(thousand|million|billion|trillion)s?\b", re.I)
SEEN = re.compile(r"\b(?:the (?:diagram|chart|figure|plot|graph) (?:shows|above|below)|the instructor|the speaker|"
                  r"the video|the slide|this lesson|the lesson|this course|the course|the notebook)\b", re.I)


# ---------------------------------------------------------------- the source

def load_source(folder: Path) -> dict:
    data = json.loads((folder / "source.json").read_text())
    for s in data["segments"]:
        s["seconds"] = seconds(s.get("start"))
    return data


def seconds(stamp) -> float | None:
    if not stamp or not re.fullmatch(r"\d+(:\d\d){1,2}", str(stamp)):
        return None
    total = 0
    for part in str(stamp).split(":"):
        total = total * 60 + int(part)
    return float(total)


WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
WORDS.update({w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)})
MULT = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}


def spoken_numbers(text: str) -> str:
    """Numbers said in words become digits too ("four and a half" → 4.5, "thirty six percent" → 36%),
    so a number of the article is found in the narration however it was transcribed.
    The original words are kept: the result is the text plus the digits found."""
    out, tokens = [], re.findall(r"[a-z]+|\S", text.lower().replace("-", " "))
    i = 0
    while i < len(tokens):
        value, j, current = None, i, 0
        while j < len(tokens) and (tokens[j] in WORDS or tokens[j] in MULT or (tokens[j] == "and" and value is not None)):
            t = tokens[j]
            if t in WORDS:
                current += WORDS[t]
            elif t in MULT:
                current = max(current, 1) * MULT[t]
            value = current
            j += 1
        if value is not None:
            if tokens[j - 1] == "and":
                j -= 1
            if tokens[j:j + 3] == ["and", "a", "half"]:
                value += 0.5
                j += 3
            number = f"{value:g}"
            if j < len(tokens) and tokens[j] == "percent":
                number += "%"
            out.append(number)
            i = j
        else:
            i += 1
    return text + " " + " ".join(out)


def clean_transcript(text: str) -> str:
    """No timestamps (00:01:02, 1:23) in what numbers are searched in."""
    return re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\b", " ", text or "")


def ocr_texts(folder: Path, segments: list) -> dict:
    """The words on each image (dark slides inverted, ×2), read once: pipeline/ocr.json."""
    cache_path = folder / "pipeline" / "ocr.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    missing = [i for s in segments for i in s["images"] if i not in cache]
    if missing:
        import pytesseract
        from PIL import Image
        from .filter import ocr_ready
        for image in missing:
            cache[image] = pytesseract.image_to_string(ocr_ready(Image.open(folder / image)))
        cache_path.parent.mkdir(exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    return cache


def evidence(segments: list, ocr: dict) -> dict[str, str]:
    """For each segment id: what can be checked there (narration with spoken numbers, and screen text)."""
    out = {}
    for s in segments:
        said = clean_transcript(s.get("text", ""))
        shown = " ".join(ocr.get(i, "") for i in s["images"])
        out[s["id"]] = spoken_numbers(said) + "\n" + shown
    return out


CODE_LINE = re.compile(r"^\s*(?:import |from \w+ import|def |class |\$ |>>> |\w+\s*=\s*\S|\w+\(.*\)\s*$)", re.M)


def classify_visuals(folder: Path, segments: list, ocr: dict) -> dict[str, str]:
    """Free: what each image is (code, text slide, figure), so the writer knows what it can redraw.
    Thresholds in config (screen_min_code_lines, visual_max_words)."""
    kinds = {}
    for s in segments:
        for image in s["images"]:
            text = ocr.get(image, "")
            if len(CODE_LINE.findall(text)) >= CONFIG["screen_min_code_lines"]:
                kinds[image] = "code"
            elif len(text.split()) < CONFIG["visual_max_words"] * 4:
                kinds[image] = "figure"
            else:
                kinds[image] = "text slide"
    return kinds


# ---------------------------------------------------------------- writing

def corrections() -> str:
    return RULES.read_text().strip() if RULES.exists() else ""


def system_prompt() -> str:
    prompt = WRITE_ARTICLE.format(language=CONFIG.get("article_language", "English"))
    extra = corrections()
    if extra:
        prompt += "\n\nCORRECTIONS FROM PAST REVIEWS (each one is a rule):\n" + extra
    return prompt


def writer_input(folder: Path, kinds: dict) -> list:
    from .llm import parts_from_source
    parts = parts_from_source(folder, CONFIG["image_max_width"])
    if kinds:
        parts.insert(1, ("text", "IMAGE KINDS (from code): " +
                         "; ".join(f"{Path(k).name}: {v}" for k, v in kinds.items())))
    reference = CONFIG.get("style_reference")
    if reference and (cfg.ROOT.parent / reference).exists():
        parts.insert(1, ("text", "A PAGE WHOSE STYLE TO FOLLOW (not its content):\n"
                         + (cfg.ROOT.parent / reference).read_text()[:12000]))
    return parts


def call_model(node: str, content: list, system: str) -> tuple[str, dict]:
    from .llm import call, call_batch, cost, key
    provider, model, *options = CONFIG["nodes"][node]
    effort = options[0] if options else None
    if "batch" in options[1:]:
        text, usage = call_batch(model, key(provider), content, system, effort)
    else:
        text, usage = call(provider, model, key(provider), content, system, effort)
    now = datetime.now().astimezone()
    return text, {"node": node, "model": model,
                  "tokens_in": usage.get("prompt_tokens", usage.get("input_tokens", 0)),
                  "tokens_out": usage.get("completion_tokens", usage.get("output_tokens", 0)),
                  "cost_usd": cost(provider, model, usage, CONFIG["prices"], now) or 0.0,
                  "at": now.isoformat(timespec="seconds")}


# ---------------------------------------------------------------- reading the answer

def block(raw: str, name: str) -> str | None:
    m = re.search(rf"<{name}>\s*(.*?)\s*</{name}>", raw, re.S)
    return m.group(1) if m else None


def parse(raw: str) -> dict:
    out, problems = {"article": block(raw, "article") or ""}, []
    for name, empty in (("plan", {}), ("coverage", {}), ("conflicts", [])):
        text = block(raw, name)
        if text is None:
            problems.append(f"the <{name}> block is missing")
            out[name] = empty
            continue
        try:
            out[name] = yaml.safe_load(text) or empty
        except yaml.YAMLError as error:
            problems.append(f"the <{name}> block is not valid YAML: {str(error)[:120]}")
            out[name] = empty
    if not out["article"].strip():
        problems.append("the <article> block is missing or empty")
    out["problems"] = problems
    return out


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.USub: operator.neg}


def compute(expression: str) -> float:
    """+ - * / and brackets on numbers, nothing else."""
    def ev(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return OPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
            return OPS[type(node.op)](ev(node.operand))
        raise ValueError(f"not a calculation: {expression}")
    return ev(ast.parse(expression.replace("%", "").replace("×", "*").replace("−", "-"), mode="eval").body)


def resolve_calcs(article: str) -> tuple[str, list[dict]]:
    """{calc: 0.92 - 0.36} → 0.56, computed by code; each one is listed on the review sheet."""
    done = []

    def replace(m):
        try:
            value = compute(m.group(1))
        except (ValueError, SyntaxError, ZeroDivisionError) as error:
            done.append({"expression": m.group(1), "error": str(error)})
            return m.group(0)
        text = f"{value:.3g}" if abs(value) < 1000 else f"{value:,.0f}"
        done.append({"expression": m.group(1), "value": text})
        return text
    return CALC.sub(replace, article), done


# ---------------------------------------------------------------- checks (code, free)

def alert(severity: str, rule: str, detail: str, where: str = "") -> dict:
    return {"severity": severity, "rule": rule, "detail": detail, "where": where}


def sections(article: str) -> list[dict]:
    parts = re.split(r"^(## .+)$", article, flags=re.M)
    out = [{"title": "(opening)", "body": parts[0]}] if parts[0].strip() else []
    for i in range(1, len(parts), 2):
        out.append({"title": parts[i][3:].strip(), "body": parts[i + 1]})
    return out


def visuals(article: str) -> list[dict]:
    out = []
    for m in VISUAL.finditer(article):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        fields = dict(re.findall(r"^\s*(\w[\w/ ]*):\s*(.+)$", m.group(2), re.M))
        out.append({**attrs, **{k.lower(): v.strip() for k, v in fields.items()}, "block": m.group(0)})
    return out


def prose(article: str) -> str:
    """What the reader reads as text: no visual blocks, no callout fences."""
    return VISUAL.sub("", article)


def sentences(text: str) -> list[str]:
    text = re.sub(r"^:::.*$", "", text, flags=re.M)
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“(*])|\n{2,}|\n(?=[-*] |#)", text) if s.strip()]


def numbers(text: str) -> list[str]:
    text = ANCHOR.sub(" ", text)
    found = []
    for raw in NUMBER.findall(text):
        n = raw.replace("−", "-").replace(",", "").lstrip("+")
        try:
            value = float(n.rstrip("%"))
        except ValueError:
            continue
        if value.is_integer() and 0 <= abs(value) <= 10 and not n.endswith("%"):
            continue                                     # small counts
        if 1900 <= value <= 2100 and value.is_integer():
            continue                                     # years
        found.append(n.lstrip("-"))
    return found


def number_in(n: str, text: str) -> bool:
    bare = n.rstrip("%")
    variants = {bare, bare.rstrip("0").rstrip(".") if "." in bare else bare}
    if bare.startswith("0."):
        variants.add(bare[1:])                          # .936
    plain = text.replace(",", "")
    return any(re.search(rf"(?<![\d.]){re.escape(v)}(?![\d])", plain) for v in variants if v)


def check(parsed: dict, source: dict, proof: dict) -> list[dict]:
    """Every rule that code can prove. Critical = the article cannot ship."""
    alerts = [alert("critical", "format", p) for p in parsed["problems"]]
    segments = {s["id"]: s for s in source["segments"]}
    article, plan, coverage = parsed["article"], parsed["plan"] or {}, parsed["coverage"] or {}
    is_video = any(s.get("seconds") is not None for s in segments.values())

    # coverage: every segment, verified
    if isinstance(coverage, dict):
        listed = {str(k) for k in coverage}
        for sid, s in segments.items():
            words = len((s.get("text") or "").split())
            if sid not in listed:
                alerts.append(alert("critical", "coverage", f"{sid} ({words} words) is not in the coverage table", sid))
            elif str(coverage[sid]).lower().startswith("omitted") and words >= 80:
                alerts.append(alert("minor", "coverage", f"{sid} omitted although it has {words} words: "
                                    f"{coverage[sid]}", sid))
        for sid in listed - set(segments):
            alerts.append(alert("critical", "coverage", f"{sid} is in the coverage table but not in the source", sid))
        plan_ids = {str(x.get("id")) for x in plan.get("sections", []) if isinstance(x, dict)}
        for sid, target in coverage.items():
            if not str(target).lower().startswith("omitted") and plan_ids and str(target) not in plan_ids:
                alerts.append(alert("minor", "coverage", f"{sid} goes to section {target}, which the plan does not have", sid))

    # the story
    parts = [p for p in sections(article) if p["title"] != "(opening)"]
    planned = [x for x in plan.get("sections", []) if isinstance(x, dict)]
    if planned and len(planned) != len(parts):
        alerts.append(alert("minor", "plan", f"the plan has {len(planned)} sections, the article {len(parts)}"))
    if not any(re.search(r"limit|catch|break|fail|caveat|where it stops|limite", p["title"], re.I) for p in parts) \
            and not any(re.search(r"limit", str(x.get("question", "")) + str(x.get("title", "")), re.I) for x in planned):
        alerts.append(alert("critical", "plan", "no limits section"))
    for p in parts:
        if re.match(r"(reading|mechanism|takeaway|summary|introduction|conclusion)\b", p["title"], re.I):
            alerts.append(alert("minor", "plan", f"scaffolding heading: {p['title']}", p["title"]))
    last = prose(article).strip().splitlines()[-1:] if article.strip() else []
    if last and not ANCHOR.sub("", last[0]).strip().endswith("?"):
        alerts.append(alert("minor", "plan", "the article does not end on a question to the reader"))

    # anchors
    for m in ANCHOR.finditer(article):
        sid, where = m.group(1), (m.group(2) or "").strip()
        if sid not in segments:
            alerts.append(alert("critical", "anchor", f"[{m.group(0)[1:-1]}] points to a segment that does not exist", m.group(0)))
            continue
        t = seconds(where)
        start = segments[sid].get("seconds")
        if t is not None and start is not None:
            nxt = [s["seconds"] for s in source["segments"] if s.get("seconds") is not None and s["seconds"] > start]
            end = min(nxt) if nxt else float("inf")
            if not start - 2 <= t < end + 2:
                alerts.append(alert("critical", "anchor", f"{m.group(0)}: {where} is not inside {sid}, which starts at "
                                    f"{segments[sid]['start']}", m.group(0)))

    # numbers and scale words: each is anchored, and found where its anchor points
    every = "\n".join(proof.values())
    for sentence in sentences(prose(article)):
        anchored = [a.group(1) for a in ANCHOR.finditer(sentence) if a.group(1) in segments]
        nums = numbers(sentence)
        text = re.sub(r"\s+", " ", ANCHOR.sub("", sentence))[:160]
        for n in nums:
            if FROM_FIGURE.search(sentence):
                alerts.append(alert("info", "number", f"{n} read from a figure: check it on the image", text))
            elif not anchored:
                alerts.append(alert("critical", "number", f"{n} has no anchor", text))
            elif any(number_in(n, proof[a]) for a in anchored):
                continue
            elif number_in(n, every):
                alerts.append(alert("minor", "number", f"{n} is in the source, but not in {', '.join(anchored)}", text))
            else:
                alerts.append(alert("critical", "number", f"{n} is not in the source (narration or screen)", text))
        for m in SCALE.finditer(ANCHOR.sub("", sentence)):
            if m.group(0).lower() not in every.lower():
                alerts.append(alert("critical", "number", f"« {m.group(0)} » is not what the source says", text))

    # visuals: one per idea, each anchored on what it shows
    shown = visuals(article)
    for v in shown:
        name = v.get("id", "?")
        if v.get("kind") not in KINDS:
            alerts.append(alert("minor", "visual", f"{name}: unknown kind {v.get('kind')!r}", name))
        if v.get("method") not in METHODS:
            alerts.append(alert("critical", "visual", f"{name}: method must be regenerate, redraw or explain", name))
        ids = [x.strip() for x in v.get("from", "").split(",") if x.strip()]
        if not ids:
            alerts.append(alert("critical", "visual", f"{name}: not anchored (from=…)", name))
        for sid in ids:
            if sid not in segments:
                alerts.append(alert("critical", "visual", f"{name}: from={sid} does not exist", name))
            elif v.get("method") == "redraw" and not segments[sid]["images"]:
                alerts.append(alert("critical", "visual", f"{name}: redraw from {sid}, which has no image", name))
        if v.get("method") == "explain" and "ours" not in v.get("caption", "").lower() \
                and "our " not in v.get("caption", "").lower():
            alerts.append(alert("minor", "visual", f"{name}: an explanatory diagram must say it is ours in its caption", name))
    for p in parts:
        if not VISUAL.search(p["body"]) and not re.search(r"limit|catch|caveat", p["title"], re.I):
            alerts.append(alert("minor", "visual", f"section « {p['title']} » has no visual (one visual per idea)", p["title"]))
    words = len(re.findall(r"\w+", ANCHOR.sub("", prose(article))))
    if shown:
        per = words / len(shown)
        if not 40 <= per <= 250:
            alerts.append(alert("minor", "visual", f"{per:.0f} words of text per visual on average (aim: about 80)"))

    # what the reader cannot see, and the conflicts of the source
    for m in SEEN.finditer(prose(article)):
        alerts.append(alert("minor", "style", f"« {m.group(0)} »: say where to look, never how the source teaches", m.group(0)))
    for c in parsed["conflicts"] or []:
        sides = c.get("sides", []) if isinstance(c, dict) else []
        values = [[n.replace(",", "") for n in NUMBER.findall(ANCHOR.sub("", str(s)))][-1:] for s in sides]
        if len(values) >= 2 and all(values) and not all(number_in(v[0], ANCHOR.sub("", article)) for v in values):
            alerts.append(alert("critical", "conflict", f"conflict on {c.get('what')}: the article keeps only one side",
                                str(c.get("what"))))
    return alerts


def gate(alerts: list[dict]) -> str:
    """Nothing ships while a critical alert stands (a judge can only clear it as a false alarm)."""
    standing = [a for a in alerts if a["severity"] == "critical" and a.get("verdict") != "false_alarm"]
    return "blocked" if standing else "ready for review"


# ---------------------------------------------------------------- judge (only on alerts) and fix

def judge_alerts(folder: Path, alerts: list[dict], article: str) -> tuple[list[dict], dict | None]:
    from .llm import parts_from_source
    doubtful = [a for a in alerts if a["severity"] in ("critical", "minor") and a["rule"] in ("number", "anchor", "conflict")]
    if not doubtful:
        return alerts, None
    listing = "\n".join(f"{n}. [{a['rule']}] {a['detail']} — in: {a['where']}" for n, a in enumerate(doubtful, 1))
    content = parts_from_source(folder, CONFIG["image_max_width"]) + [("text", "ARTICLE:\n" + article),
                                                                       ("text", "ALERTS:\n" + listing)]
    text, spent = call_model("check_article", content, JUDGE_ALERTS)
    try:
        verdicts = parse_json(text).get("verdicts", [])
    except (ValueError, AttributeError):
        verdicts = []
    for v in verdicts:
        i = v.get("alert", 0) - 1
        if 0 <= i < len(doubtful):
            doubtful[i].update({"verdict": v.get("verdict"), "judge": v.get("explanation"),
                                "judge_quote": v.get("source_quote")})
    return alerts, spent


def fix_sections(folder: Path, raw: str, alerts: list[dict]) -> tuple[str, list[dict]]:
    """Rewrite only the sections where a critical alert stands, one call each, and put them back."""
    from .llm import parts_from_source
    article = block(raw, "article") or ""
    costs = []
    for part in sections(article):
        problems = [a for a in alerts if a["severity"] == "critical" and a.get("verdict") != "false_alarm"
                    and a["where"] and a["where"][:60] in part["body"] + part["title"]]
        if not problems:
            continue
        text = (f"## {part['title']}" if part["title"] != "(opening)" else "") + part["body"]
        content = parts_from_source(folder, CONFIG["image_max_width"])
        content.append(("text", FIX_SECTION.format(problems="\n".join(f"- {a['detail']}" for a in problems),
                                                   section=text)))
        new, spent = call_model("write_article_fix", content, system_prompt())
        costs.append(spent)
        article = article.replace(text.strip(), new.strip())
    return raw.replace(block(raw, "article") or "", article), costs


# ---------------------------------------------------------------- publication text

def publishable(folder: Path) -> str:
    """The article to publish, or an error: a blocked article never ships."""
    state = json.loads((folder / "pipeline" / "article.json").read_text())
    if state.get("status") != "ready for review":
        raise RuntimeError(f"{folder.name}: the article is {state.get('status')}; open pipeline/review.html")
    return publish_text((folder / "pipeline" / "article.md").read_text(), load_source(folder)["meta"])


def publish_text(article: str, meta: dict) -> str:
    """What goes online: anchors become small timestamp links to the source when it has a URL (so anyone
    can check), otherwise they are removed. Visual blocks stay for the drawing step."""
    url = meta.get("url", "")

    def link(m):
        t = seconds((m.group(2) or "").strip())
        if url and t is not None and ("youtube.com" in url or "youtu.be" in url):
            sep = "&" if "?" in url else "?"
            return f"<sup>[{m.group(2).strip()}]({url}{sep}t={int(t)})</sup>"
        return ""
    return re.sub(r"\s+(?=<sup>)", "", ANCHOR.sub(link, article)).strip() + "\n"


# ---------------------------------------------------------------- the review sheet

def review_sheet(folder: Path, source: dict, parsed: dict, alerts: list[dict], calcs: list, status: str,
                 costs: list, kinds: dict, proof: dict) -> str:
    """What Saloua reads instead of the whole article: numbers → anchors, coverage, plan, conflicts,
    visuals, alerts. Saved as pipeline/review.html."""
    e = html.escape
    segments = {s["id"]: s for s in source["segments"]}
    plan, coverage = parsed["plan"] or {}, parsed["coverage"] or {}
    url = source["meta"].get("url", "")

    def at(sid):
        s = segments.get(sid)
        if not s:
            return e(sid)
        t = s.get("seconds")
        label = f"{sid} · {s.get('start')}" if s.get("start") else sid
        if url and t is not None and "youtu" in url:
            return f'<a href="{e(url)}{"&" if "?" in url else "?"}t={int(t)}">{e(label)}</a>'
        return e(label)

    rows = []
    for sentence in sentences(prose(parsed["article"])):
        for n in numbers(sentence):
            ids = [a.group(1) for a in ANCHOR.finditer(sentence)]
            where = next(("narration" if number_in(n, spoken_numbers(clean_transcript(segments[i].get("text", ""))))
                          else "screen" for i in ids if i in proof and number_in(n, proof[i])), "—")
            rows.append(f"<tr class={'ok' if where != '—' else 'bad'}><td><b>{e(n)}</b></td>"
                        f"<td>{e(ANCHOR.sub('', sentence)[:220])}</td><td>{', '.join(at(i) for i in ids) or '—'}</td>"
                        f"<td>{where}</td></tr>")
    cov = []
    for s in source["segments"]:
        target = str(coverage.get(s["id"], "— missing —")) if isinstance(coverage, dict) else "?"
        omitted = target.lower().startswith("omitted") or target.startswith("—")
        cov.append(f"<tr class={'bad' if omitted else ''}><td>{at(s['id'])}</td><td>{e(s.get('title') or '')}</td>"
                   f"<td>{len((s.get('text') or '').split())}</td><td>{len(s['images'])}</td><td>{e(target)}</td></tr>")
    secs = "".join(f"<li><b>{e(str(x.get('title')))}</b> — <i>{e(str(x.get('question')))}</i> "
                   f"({e(', '.join(map(str, x.get('sources', []))))}; {e(str(x.get('visual', '')))})</li>"
                   for x in plan.get("sections", []) if isinstance(x, dict))
    conf = "".join(f"<li><b>{e(str(c.get('what')))}</b>: {' ⟷ '.join(e(str(s)) for s in c.get('sides', []))}</li>"
                   for c in parsed["conflicts"] or [] if isinstance(c, dict)) or "<li>none declared</li>"
    vis = []
    for v in visuals(parsed["article"]):
        imgs = "".join(f'<img src="../{e(i)}" title="{e(kinds.get(i, ""))}">'
                       for sid in v.get("from", "").split(",") for i in segments.get(sid.strip(), {}).get("images", []))
        vis.append(f"<tr><td>{e(v.get('id', '?'))}</td><td>{e(v.get('kind', ''))}</td><td>{e(v.get('method', ''))}</td>"
                   f"<td>{e(v.get('shows', ''))}<br><small>{e(v.get('caption', ''))}</small></td><td>{imgs}</td></tr>")
    al = "".join(f"<tr class={a['severity']}><td>{a['severity']}</td><td>{a['rule']}</td><td>{e(a['detail'])}"
                 + (f"<br><small>judge: {e(str(a.get('verdict')))} — {e(str(a.get('judge')))}</small>" if a.get("verdict") else "")
                 + f"</td><td><small>{e(a['where'][:120])}</small></td></tr>" for a in alerts) or "<tr><td>none</td></tr>"
    calc = "".join(f"<li>{e(c['expression'])} = <b>{e(c.get('value', c.get('error', '')))}</b></li>" for c in calcs)
    spent = sum(c.get("cost_usd", 0) for c in costs)
    page = f"""<!doctype html><meta charset="utf-8"><title>Review · {e(source['meta'].get('title', ''))}</title>
<style>body{{font:14px/1.45 system-ui;margin:24px auto;max-width:1100px;color:#222}}
table{{border-collapse:collapse;width:100%;margin:8px 0 24px}} td,th{{border-bottom:1px solid #e3e3e3;padding:5px 8px;vertical-align:top;text-align:left}}
.status{{font-size:20px;padding:10px 14px;border-radius:8px;display:inline-block}}
.blocked{{background:#fde2dd;color:#a3321f}} .ready{{background:#dff3ef;color:#1d6f61}}
tr.bad td,tr.critical td{{background:#fff1ee}} tr.minor td{{background:#fffbea}} tr.info td{{color:#666}}
img{{max-width:220px;border:1px solid #ddd;border-radius:4px;margin:2px}}</style>
<h1>{e(source['meta'].get('title', ''))}</h1>
<p class="status {'blocked' if status == 'blocked' else 'ready'}">{'⛔ BLOCKED: fix the critical alerts' if status == 'blocked' else '✓ Ready for review'}</p>
<p>{sum(a['severity'] == 'critical' for a in alerts)} critical, {sum(a['severity'] == 'minor' for a in alerts)} minor alerts ·
cost {spent:.3f} $ · <a href="article.md">article.md</a></p>
<h2>1. Alerts (code{', then judge' if any(a.get('verdict') for a in alerts) else ''})</h2><table>{al}</table>
<h2>2. Numbers → anchors</h2><p>Each number of the article, the sentence, its anchor, and where code found it.</p>
<table><tr><th>number</th><th>sentence</th><th>anchor</th><th>found in</th></tr>{''.join(rows)}</table>
{f'<h3>Computed by code</h3><ul>{calc}</ul>' if calc else ''}
<h2>3. Plan</h2><p><b>Hook:</b> {e(str(plan.get('hook', '')))}<br><b>Running example:</b> {e(str(plan.get('running_example', '')))}<br>
<b>Metaphor:</b> {e(str(plan.get('metaphor', '')))}<br><b>Recurring object:</b> {e(str(plan.get('recurring_object', '')))}</p><ol>{secs}</ol>
<h2>4. Conflicts in the source</h2><ul>{conf}</ul>
<h2>5. Coverage</h2><table><tr><th>segment</th><th>chapter</th><th>words</th><th>images</th><th>→ section</th></tr>{''.join(cov)}</table>
<h2>6. Visuals</h2><table><tr><th>id</th><th>kind</th><th>method</th><th>shows</th><th>source image</th></tr>{''.join(vis)}</table>"""
    (folder / "pipeline" / "review.html").write_text(page)
    return page


# ---------------------------------------------------------------- run

def run(folder: Path, write: bool = True, judge: bool = False, fix: bool = False) -> dict:
    folder = folder.resolve()
    out = folder / "pipeline"
    out.mkdir(exist_ok=True)
    source = load_source(folder)
    ocr = ocr_texts(folder, source["segments"])
    proof = evidence(source["segments"], ocr)
    kinds = classify_visuals(folder, source["segments"], ocr)
    state_path = out / "article.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"costs": []}
    raw_path = out / "article.raw.md"
    if write or not raw_path.exists():
        raw, spent = call_model("write_article", writer_input(folder, kinds), system_prompt())
        raw_path.write_text(raw)
        state["costs"].append(spent)
    raw = raw_path.read_text()
    parsed = parse(raw)
    parsed["article"], calcs = resolve_calcs(parsed["article"])
    alerts = check(parsed, source, proof)
    if fix and gate(alerts) == "blocked":
        raw, spent = fix_sections(folder, raw, alerts)
        raw_path.write_text(raw)
        state["costs"] += spent
        parsed = parse(raw)
        parsed["article"], calcs = resolve_calcs(parsed["article"])
        alerts = check(parsed, source, proof)
    if judge:
        alerts, spent = judge_alerts(folder, alerts, parsed["article"])
        if spent:
            state["costs"].append(spent)
    status = gate(alerts)
    (out / "article.md").write_text(parsed["article"])
    state.update({"status": status, "plan": parsed["plan"], "coverage": parsed["coverage"],
                  "conflicts": parsed["conflicts"], "alerts": alerts, "calcs": calcs, "image_kinds": kinds,
                  "corrections_read": bool(corrections()), "at": datetime.now().isoformat(timespec="seconds")})
    state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False, default=str))
    review_sheet(folder, source, parsed, alerts, calcs, status, state["costs"], kinds, proof)
    return state


def main() -> None:
    parser = argparse.ArgumentParser(description="write_article → check → review sheet, for one source folder")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--check", action="store_true", help="check the last answer again, no model call")
    parser.add_argument("--judge", action="store_true", help="an LLM judge on the alerts only")
    parser.add_argument("--fix", action="store_true", help="rewrite only the sections with critical alerts")
    args = parser.parse_args()
    state = run(args.folder, write=not (args.check or args.fix), judge=args.judge, fix=args.fix)
    crit = sum(a["severity"] == "critical" for a in state["alerts"])
    print(f"{state['status'].upper()}: {crit} critical, {len(state['alerts']) - crit} other alerts · "
          f"{sum(c.get('cost_usd', 0) for c in state['costs']):.3f} $ · open {args.folder}/pipeline/review.html")


if __name__ == "__main__":
    main()
