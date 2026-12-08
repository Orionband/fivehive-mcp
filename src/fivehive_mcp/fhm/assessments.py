"""MCQ sets (website "test") and digital FRQ sets (website "frq") in FHM.

Front matter for both: type, title, authors, topics, plus
  time: minutes on the clock (required; ask the user when the source has none)
  calculator: not-allowed | allowed | fourFunction | scientific | graphing
"""

from __future__ import annotations

import html
import re

from .parse import (CompileResult, Document, Problem, _Ctx, _question_text, _stable_id, compile_question,
                    metadata_from)
from .render import _question_text as render_text, render_front_matter, render_question

CALCULATOR_TYPES = {"fourFunction", "scientific", "graphing"}


def _settings(doc: Document, problems: list, minutes_key: str) -> dict:
    out = {}
    raw = doc.meta.get("time", "").strip()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:min(?:ute)?s?)?", raw, re.I)
    if m:
        out[minutes_key] = float(m.group(1))
    else:
        problems.append(Problem(doc.meta_lines.get("time", 1),
                                'Add "time: N" (minutes on the clock) to the front matter. If the source does not say, ask the user.'))
    calculator = doc.meta.get("calculator", "").strip()
    if calculator in {"allowed", "not-allowed"}:
        out["calculatorDefault"] = calculator
    elif calculator in CALCULATOR_TYPES:
        out["calculatorDefault"], out["calculatorType"] = "allowed", calculator
    elif calculator:
        problems.append(Problem(doc.meta_lines.get("calculator", 1),
                                "calculator must be not-allowed, allowed, fourFunction, scientific or graphing."))
    return out


def _numbered(block) -> list[tuple[int, str]]:
    if "body" in block:
        return [(n, l) for n, l in block["body"]]
    return [(block["line"] + 1 + i, l) for i, l in enumerate(block["text"].split("\n"))]


def _directions(doc, ctx, pointer) -> tuple[str, list]:
    blocks = [b for b in doc.blocks if b["t"] == "directions"]
    if len(blocks) > 1:
        ctx.problems.append(Problem(blocks[1]["line"], "Use one ::: directions block per set."))
    if not blocks:
        return "", []
    return _question_text(_numbered(blocks[0]), ctx, pointer, pointer + "Files")


def mcq_stimuli(doc):
    """Effective shared content per question, also used by fidelity checks."""
    content={};shared=[];first=last=None;ordinal=0
    for block in doc.blocks:
        if block['t']=='stimulus':
            shared=_numbered(block)
            label=' '.join(v for _,v in shared)
            bounds=re.match(r'(?:Questions?|Use this prompt for questions)\s+(\d+)\s*(?:[-–—]|to)\s*(\d+)(?=\s|[.:;]|$)',label,re.I)
            first,last=(int(bounds[1]),int(bounds[2])) if bounds else (None,None)
        elif block['t']=='question':
            ordinal+=1
            if last is not None and ordinal>last:shared=[];first=last=None
            content[id(block)]=block['content'] or (shared if first is None or ordinal>=first else [])
    return content


def compile_mcq_set(doc: Document, image_url=None) -> CompileResult:
    problems = list(doc.problems)
    ctx = _Ctx(image_url, problems)
    directions, directions_files = _directions(doc, ctx, "/directions")
    questions, block_lines = [], []
    stimuli=mcq_stimuli(doc)
    for block in doc.blocks:
        t = block["t"]
        if t == "stimulus":
            continue
        elif t == "question":
            if block["kind"] == "frq":
                problems.append(Problem(block["line"], "MCQ sets hold mcq or multi questions; put free-response questions in an frq-set."))
                continue
            q = dict(block)
            index = len(questions)
            q['content']=stimuli[id(block)]
            compiled = compile_question(q, ctx, f"/questions/{index}")
            compiled["id"] = _stable_id("q", index)
            questions.append(compiled)
            block_lines.append({"line": block["line"], "end": block["end"]})
        elif t not in {"directions"}:
            problems.append(Problem(block["line"], "MCQ sets only contain ::: directions, ::: stimulus and ::: question blocks."))
    if directions_files:
        problems.append(Problem(1, "Images in directions are not shown for MCQ sets; move them into a stimulus."))
    settings = _settings(doc, problems, "minutes")
    content = {"directions": directions, "questions": questions, "time": int(round(settings.pop("minutes", 0) * 60)), **settings}
    return CompileResult(content, metadata_from(doc), block_lines, ctx.images, ctx.autofixes, problems)


def _rich(lines, ctx, pointer, files_pointer):
    return _question_text(lines, ctx, pointer, files_pointer)


def compile_frq_set(doc: Document, image_url=None) -> CompileResult:
    problems = list(doc.problems)
    ctx = _Ctx(image_url, problems)
    directions, directions_files = _directions(doc, ctx, "/directions")
    questions, block_lines = [], []
    for block in doc.blocks:
        t = block["t"]
        if t == "frq":
            qi = len(questions)
            base = f"/questions/{qi}"
            stimulus, stimulus_files = _rich(block["stimulus"], ctx, base + "/stimulus", base + "/stimulusFiles")
            parts = []
            if not block["parts"]:
                problems.append(Problem(block["line"], 'An frq block needs at least one "part A: prompt" line.'))
            for pi, part in enumerate(block["parts"]):
                pbase = f"{base}/parts/{pi}"
                prompt, prompt_files = _rich(part["prompt"], ctx, pbase + "/prompt", pbase + "/promptFiles")
                criteria = []
                for ci, crit in enumerate(part["criteria"]):
                    if crit["points"] != int(crit["points"]):
                        problems.append(Problem(crit["line"], "Criterion points must be whole numbers; the website rounds fractions."))
                    cbase = f"{pbase}/criteria/{ci}"
                    description, files = _rich(crit["text"], ctx, cbase + "/description", cbase + "/descriptionFiles")
                    criteria.append({"id": _stable_id("criterion", qi, pi, ci), "description": description,
                                     "descriptionFiles": files, "descriptionFormat": "html", "points": int(crit["points"])})
                if not criteria:
                    problems.append(Problem(part["line"], f"Part {part['label']} has no scoring criteria. Add them from the source, or ask the user."))
                parts.append({"id": _stable_id("part", qi, pi), "title": f"Part {part['label']}", "prompt": prompt,
                              "promptFiles": prompt_files, "answerType": "text", "status": "public", "criteria": criteria})
            questions.append({"id": _stable_id("frq", qi), "stimulus": stimulus, "stimulusFiles": stimulus_files, "parts": parts})
            block_lines.append({"line": block["line"], "end": block["end"]})
        elif t != "directions":
            problems.append(Problem(block["line"], "FRQ sets only contain ::: directions and ::: frq blocks."))
    settings = _settings(doc, problems, "timeLimitMinutes")
    content = {"title": doc.meta.get("title", "").strip(), "directions": directions, "directionsFiles": directions_files,
               "questions": questions, **settings}
    return CompileResult(content, metadata_from(doc), block_lines, ctx.images, ctx.autofixes, problems)


# ---------------------------------------------------------------- rendering

def _meta(kind, metadata, content, minutes):
    calculator = content.get("calculatorType") or content.get("calculatorDefault") or ""
    return {"type": kind, "title": metadata.get("title", "") or content.get("title", ""), "authors": metadata.get("author", ""),
            "topics": ", ".join(metadata.get("topics", []) or []),
            "time": (f"{minutes:g}" if isinstance(minutes, (int, float)) else ""), "calculator": calculator}


def _directions_block(value, files, image_number) -> list[str]:
    lines = render_text({"value": value or "", "files": files or []}, image_number)
    return ["::: directions", *lines, ":::"] if lines else []


def render_mcq_set(content: dict, metadata: dict, image_number=None) -> str:
    seconds = content.get("time")
    minutes = seconds / 60 if isinstance(seconds, (int, float)) and seconds else None
    parts = [render_front_matter(_meta("mcq-set", metadata, content, minutes))]
    directions = _directions_block(content.get("directions"), [], image_number)
    if directions:
        parts.append("\n".join(directions))
    parts.extend(render_question(q, image_number) for q in content.get("questions", []) or [])
    return "\n\n".join(parts) + "\n"


def render_frq_set(content: dict, metadata: dict, image_number=None) -> str:
    parts = [render_front_matter(_meta("frq-set", metadata, content, content.get("timeLimitMinutes")))]
    directions = _directions_block(content.get("directions"), content.get("directionsFiles"), image_number)
    if directions:
        parts.append("\n".join(directions))
    for question in content.get("questions", []) or []:
        out = ["::: frq"]
        stimulus = render_text({"value": question.get("stimulus", ""), "files": question.get("stimulusFiles", [])}, image_number)
        if stimulus:
            out += ["stimulus:", *stimulus]
        for index, part in enumerate(question.get("parts", []) or []):
            label = re.sub(r"^part\s+", "", part.get("title") or "", flags=re.I).strip() or chr(65 + index)
            prompt = render_text({"value": part.get("prompt", ""), "files": part.get("promptFiles", [])}, image_number)
            out.append(f"part {label}: {prompt[0] if prompt else ''}".rstrip())
            out.extend(prompt[1:])
            for crit in part.get("criteria", []) or []:
                value = crit.get("description", "")
                if crit.get("descriptionFormat") != "html":
                    value = html.escape(value, quote=False)
                text = render_text({"value": value, "files": crit.get("descriptionFiles", [])}, image_number)
                points = crit.get("points", 0)
                out.append(f"criterion ({points:g} point{'s' if points != 1 else ''}): {text[0] if text else ''}".rstrip())
                out.extend(text[1:])
        out.append(":::")
        parts.append("\n".join(out))
    return "\n\n".join(parts) + "\n"
