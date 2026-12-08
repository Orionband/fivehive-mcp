"""Advisory checks and conservative, source-backed repairs. Never publication gates."""
import copy
import html
import json
import re
import unicodedata
from html.parser import HTMLParser
from .resource_files import resource_text

CONTRACT_VERSION = "fivehive-quality/1"


def unique_findings(findings):
    """Merge identical local/server findings without losing source or viewport evidence."""
    seen = set()
    result = []
    for diagnostic in findings:
        key = json.dumps(diagnostic, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            result.append(diagnostic)
    return result


def finding(code, pointer, message, **evidence):
    return {"code": code, "severity": "warning", "category": "quality", "targetPointer": pointer,
            "message": message, "suggestedAction": "Compare this field with the source, correct supported differences, and recheck.", **evidence}


def strings(value, pointer=""):
    if isinstance(value, str):
        yield pointer, value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from strings(child, pointer + "/" + str(key).replace("~", "~0").replace("/", "~1"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from strings(child, f"{pointer}/{index}")


def display_field(pointer):
    return pointer.rsplit("/", 1)[-1] in {"text", "value", "caption", "message", "title", "directions", "description", "content", "name", "prompt", "label", "modelAnswer", "feedback"} or bool(re.search(r"/items/\d+$|/content/\d+/\d+$", pointer))


def is_code(pointer, content):
    match = re.match(r"/blocks/(\d+)/", pointer)
    blocks = content.get("blocks", [])
    return bool(match and isinstance(blocks, list) and int(match[1]) < len(blocks) and isinstance(blocks[int(match[1])], dict) and blocks[int(match[1])].get("type") == "code")


def visible(value):
    # Comparisons in math are not HTML tags.
    return html.unescape(re.sub(r"</?[A-Za-z][^>]*>", " ", value))


def checks(content):
    rules = json.loads(resource_text("quality-contract.json"))["rules"]
    result = []
    for pointer, text in strings(content):
        if not display_field(pointer) or is_code(pointer, content):
            continue
        # Inline code/fences are literal content, not formatting defects.
        prose = re.sub(r"```[\s\S]*?```|<code\b[^>]*>[\s\S]*?</code>|`[^`]*`", "", text)
        for rule in rules:
            if re.search(rule["pattern"], prose):
                result.append(finding(rule["code"], pointer, rule["message"], confidence=rule.get("confidence", "suspected")))
        without_math = re.sub(r"\$@(?:(?!\$@)[^$])+\$(?!@)", "", prose)
        class Tags(HTMLParser):
            def __init__(self):
                super().__init__(); self.stack = []; self.unbalanced = False
            def handle_starttag(self, tag, attrs):
                if tag in {"b", "strong", "i", "em", "u", "mark", "a", "sup", "sub"}: self.stack.append(tag)
            def handle_endtag(self, tag):
                if tag in {"b", "strong", "i", "em", "u", "mark", "a", "sup", "sub"}:
                    if not self.stack or self.stack[-1] != tag: self.unbalanced = True
                    else: self.stack.pop()
        tags = Tags(); tags.feed(without_math)
        if tags.unbalanced or tags.stack:
            result.append(finding("UNBALANCED_INLINE_HTML", pointer, "Inline formatting tags appear unbalanced; inspect source and rendered text rather than stripping tags."))
        if "$@" in without_math or re.search(r"(?<!\\)\$[^$]*\\[A-Za-z]+[^$]*\$", without_math):
            result.append(finding("MATH_DELIMITERS", pointer, "Unclosed FiveHive math or another math delimiter; preserve currency and literal examples."))
        if re.search(r"\\(?:d?frac|sqrt|ce|qty|unit|begin|end|times|neq|int|sum|langle|rangle|sec|csc|cot|sin|cos|tan|ln|log|lim|approx|pm|div|cdot|leq|geq|to|rightleftharpoons|vec|hat|boldsymbol|text|left|right)\b|\\\||[\^_]\{[^}]+\}", without_math):
            result.append(finding("ORPHAN_MATH", pointer, "Possible LaTeX outside a supported math span."))
        if re.search(r'\\n(?!(?:eq|eg|u|abla|otin|ewcommand|ewline)\b)', without_math):
            result.append(finding('LITERAL_NEWLINE_ESCAPE', pointer, 'A literal backslash-n remains in visible prose/table content; compare source line breaks.'))
        if re.search(r'<(?:sub|sup)\b', without_math, re.I):
            result.append(finding('HTML_SUB_SUP_MATH', pointer, 'Source subscript/superscript formatting is preserved in HTML; convert mathematical notation to KaTeX.'))
        if re.search(r'[₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺≤≥≠‖]|\b(?:Na|K|H)\+|\d\s*[–-]\s*\d\s*(?:μm|µm)\b', without_math):
            result.append(finding('PLAIN_SCIENTIFIC_NOTATION', pointer, 'Mathematical/chemical notation remains outside KaTeX; inspect its context rather than wrapping arbitrary prose.'))
        for expression in re.findall(r'\$@([^$]+)\$', prose):
            if r'\frac' in expression:
                result.append(finding('USE_DFRAC', pointer, 'A fraction uses frac rather than dfrac; review exponent/root-index exceptions.'))
            if re.search(r'\\(?:lim|int|sum)(?![A-Za-z])', expression) and r'\displaystyle' not in expression:
                result.append(finding('MISSING_DISPLAYSTYLE', pointer, 'A limit, integral or summation lacks the required displaystyle.'))
            if '√' in expression:
                result.append(finding('UNICODE_RADICAL', pointer, 'A literal radical symbol remains in math; use a grouped sqrt expression.'))
            mathematical = re.sub(r'\\text\{[^{}]*\}', '', expression)
            if any(not re.search(r'\\(?:left|right)\s*$', mathematical[:m.start()]) for m in re.finditer(r'(?<!\\)[()\[\]]', mathematical)):
                result.append(finding('MISSING_LEFT_RIGHT', pointer, 'Paired math delimiters lack left/right sizing; inspect grouping before correction.'))
        if re.search(r"[A-Za-z0-9)]\s*<sup>-?\d+</sup>|lim\s*<sub>|[A-Za-z]\s*<sub>[xy0-9+-]+</sub>", without_math):
            result.append(finding("HTML_SUB_SUP_MATH", pointer, "Mathematical exponents or subscripts use HTML <sup>/<sub> instead of $@...$ KaTeX."))
        if re.search(r"(?:^|\s)\*{2,3}[A-Za-z]|\u2194\ufe0f", without_math):
            result.append(finding("UNCONVERTED_MARKDOWN_OR_EMOJI", pointer, "Literal markdown asterisks or emoji variation-selector arrow remains in prose."))
        if re.search(r"\?[A-D]\.\)|\b[A-D] is (?:in)?correct,\s+[A-Z]", without_math):
            result.append(finding("JAMMED_PROSE", pointer, "Missing space or punctuation error around question/rationale boundary."))
        if text and re.fullmatch(r"(?:\s|<[^>]+>)+", text) and not re.search(r"<(?:img|br|iframe)\b", text):
            result.append(finding("EMPTY_VISIBLE_CONTENT", pointer, "This authored field contains markup but no visible text; it may be an intentional spacer."))
    if isinstance(content.get("directions"), str) and re.search(r"discord\.gg|AP\(roject\)|INTENTIONALLY LEFT BLANK|END OF EXAM", content["directions"], re.I):
        result.append(finding("TEST_BOILERPLATE", "/directions", "Test directions appear to contain scraped PDF front-matter or Discord boilerplate."))
    questions = [(q, f"/questions/{i}") for i, q in enumerate(content["questions"])] if isinstance(content.get("questions"), list) else []
    blocks = content.get("blocks", []) if isinstance(content.get("blocks"), list) else []
    cards = []
    for index, block in enumerate(blocks):
        if isinstance(block, dict) and block.get('type') == 'header':
            text = str(block.get('data', {}).get('text', ''))
            if '<u>' in text or '$@' in text or len(visible(text)) > 120:
                result.append(finding('HEADER_FORMAT', f'/blocks/{index}/data/text', 'Heading is underlined, contains math delimiters, or is unusually long; compare heading boundaries with the source.'))
        if isinstance(block, dict) and block.get('type') == 'table':
            rows = block.get('data', {}).get('content', [])
            if isinstance(rows, list):
                for r_idx, row in enumerate(rows):
                    if not isinstance(row, list):
                        continue
                    for c_idx, cell in enumerate(row):
                        if isinstance(cell, str) and re.search(r"</?(?:br|b|u|i|sup|sub|strong|em)\b[^>]*>", re.sub(r"\$@[^$]+\$", "", cell), re.I):
                            result.append(finding("TABLE_HTML_IN_PLAIN_TEXT", f"/blocks/{index}/data/content/{r_idx}/{c_idx}", "Table cells are rendered as plain text on FiveHive; HTML tags will be escaped and shown literally."))
        if isinstance(block, dict) and block.get('type') == 'image' and index + 1 < len(blocks) and isinstance(blocks[index + 1], dict) and blocks[index + 1].get('type') == 'paragraph':
            next_text = visible(str(blocks[index + 1].get('data', {}).get('text', ''))).strip()
            if next_text and len(next_text) < 120 and re.match(r"^(?:Image Source\b|Source:|Credit:)", next_text, re.I):
                result.append(finding("DETACHED_IMAGE_CAPTION", f"/blocks/{index + 1}/data/text", "Image source/credit is in a separate paragraph below the figure; move it into the image caption."))
        if not isinstance(block, dict) or not isinstance(block.get("data", {}), dict):
            continue
        if block.get('type') == 'table':
            cells = [str(cell) for row in block['data'].get('content', []) for cell in row]
            if any(re.search(r'\$@|[=√±]|\d\s*[,×]\s*\d', cell) for cell in cells):
                result.append(finding('MATH_TABLE_NOT_KATEX', f'/blocks/{index}', 'A native table contains math; use a reviewed KaTeX array under the FiveHive mathematical-table profile.'))
        if block.get('type') == 'image':
            alt = str(block['data'].get('alt', '')).strip()
            if not alt or alt.casefold() == 'image source':
                result.append(finding('EMPTY_IMAGE_ALT', f'/blocks/{index}/data/alt', 'Provide a descriptive source-backed alt; citation labels are not image descriptions.'))
        if block.get('type') == 'paragraph':
            text = block['data'].get('text', '')
            if re.fullmatch(r'\s*<(?:b|strong)>[^<]{2,100}</(?:b|strong)>\s*', text) and not re.search(r'[.!:]\s*</', text):
                result.append(finding('PSEUDO_HEADING', f'/blocks/{index}', 'A short bold paragraph may be a subsection heading; compare its role with the source.'))
        if block.get("type") == "questionsAddCard":
            cards.append(index)
            if isinstance(block.get("data", {}).get("questions"), list):
                questions.extend((q, f"/blocks/{index}/data/questions/{i}") for i, q in enumerate(block["data"]["questions"]))
    in_practice = False
    practice_started = False
    for index, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        block_type = block.get('type')
        block_text = ' '.join(t for _, t in strings(block.get('data', {})))
        practice_heading = block_type == 'header' and bool(re.match(
            r'\s*(?:practice(?: problems| questions)?|article questions|review questions)\b', visible(block_text), re.I))
        if practice_started and block_type not in {'questionsAddCard', 'delimiter'} and re.sub(r'<[^>]*>', '', visible(block_text)).strip():
            result.append(finding('TEXT_AFTER_PRACTICE', f'/blocks/{index}',
                                  'Text remains after the practice section begins. Verify that questions, answers and explanations belong inside the question cards; do not delete source content automatically.'))
        if practice_heading or block_type == 'questionsAddCard':
            practice_started = True
        if block.get("type") in {"paragraph", "header", "list"}:
            text = " ".join(t for _, t in strings(block.get("data", {})))
            if block.get("type") == "header":
                in_practice = bool(re.match(r"\s*(?:practice(?: problems| questions)?|article questions|review questions|answers|solutions)\b", visible(text), re.I))
                if in_practice and not cards:
                    result.append(finding("PRACTICE_SECTION_UNCONVERTED", f"/blocks/{index}", "A possible practice section has no interactive question card. Compare complete source questions; worked examples may be intentional."))
            if in_practice and re.match(r"\s*\d+[.)]+\s", visible(text)):
                result.append(finding("PRACTICE_NUMBERED_PROSE", f"/blocks/{index}", "A numbered item remains in the practice prose; verify whether it belongs in an interactive question."))
            if re.search(r"\b[A-D] is (?:in)?correct\.|(?:^|\n)[A-D][.)]+\s", visible(text)):
                result.append(finding("PRACTICE_IN_PROSE", f"/blocks/{index}", "Possible unconverted or duplicate practice content. Compare ownership with interactive questions; inline examples may be intentional."))
            if not cards and re.match(r"^\s*(?:Part\s*\([A-Z]\)|P[1-9]\s*:)", visible(text)):
                result.append(finding("FRQ_IN_PROSE", f"/blocks/{index}", "Possible unconverted FRQ part or rubric line in article prose; convert to a questionsAddCard or digital FRQ if appropriate."))
    for q, question_pointer in questions:
        if not isinstance(q, dict):
            continue
        stem = q.get("question", {})
        stem = stem.get("value", "") if isinstance(stem, dict) else str(stem)
        if q.get("type") == "mcq" and re.search(r"select all that apply|choose (?:two|three|all)", stem, re.I):
            result.append(finding("QUESTION_TYPE_WORDING", question_pointer, "The wording may require multiple answers; verify against the source key."))
        if stem.strip().endswith((":", ",", r"\end{array}")):
            result.append(finding("POSSIBLE_INCOMPLETE_STEM", question_pointer, "The stem may end before its question; compare with the source. This wording can also be intentional."))
        explanation = q.get("explanation", {})
        explanation = explanation.get("value", "") if isinstance(explanation, dict) else ""
        labels = set(re.findall(r"\b([A-Z]) is (?:in)?correct\.", explanation))
        if labels and any(chr(65 + i) not in labels for i in range(len(q.get("options", [])))):
            result.append(finding("RATIONALE_COVERAGE", question_pointer + "/explanation", "Per-choice rationale labels may be incomplete; verify every source explanation."))
    for question, pointer in questions:
        if not isinstance(question, dict):
            continue
        if not question.get('topic', '').strip():
            result.append(finding('MISSING_TOPIC', pointer + '/topic', 'Question has no topic; obtain it from source metadata rather than inventing it.'))
        for i, option in enumerate(question.get('options', [])):
            value = option.get('value', '')
            value = value.get('value', '') if isinstance(value, dict) else value
            if re.match(r'^\s*[A-D][.)]\s+', value):
                result.append(finding('OPTION_LABEL_PREFIX', f'{pointer}/options/{i}/value/value', 'Option includes a label that the website already supplies.'))
    return result


def pointer_get(value, pointer):
    for part in pointer.lstrip("/").split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def source_text(node):
    if node.get("kind") == "paragraph":
        return "".join(r.get("content", "") for r in node.get("runs", []))
    return " ".join(t for p, t in strings(node.get("rows", [])) if p.endswith("/content"))


def comparison_notation(text):
    """Normalize notation for heuristic token checks, never proof of math equivalence."""
    text = text.translate(str.maketrans({'ₓ': 'x', 'ᵧ': 'y', 'ₜ': 't'}))
    text = unicodedata.normalize('NFKC', visible(text))
    for command, glyph in {'Delta': 'Δ', 'theta': 'θ', 'pi': 'π'}.items():
        text = re.sub(r'\\' + command + r'\b', lambda _: glyph, text)
    text = re.sub(r'\\(?:dfrac|frac|sqrt|ce|left|right|mathbf|mathrm|text)(?![A-Za-z])', ' ', text)
    text = re.sub(r'\\(sin|cos|tan|lim|log|ln)\b', r'\1', text)
    text = re.sub(r'[_^]\{([^{}]+)\}', r'\1', text)
    text = re.sub(r'[_^]', '', text)
    return re.sub(r'\s+', ' ', re.sub(r'[{}]', ' ', text)).strip()


def comparison_source(source, mappings, content):
    """Account for schema labels/typed settings without changing authored text.

    A source label is excluded from the prose comparison only for its matching
    destination field. Numeric settings and answer keys are compared explicitly.
    """
    paths = [m.get("targetPointer", "") for m in mappings]
    findings = []
    for pointer in paths:
        if pointer in {"/time", "/timeLimitMinutes"}:
            metadata = re.fullmatch(r"Time:\s*(\d+(?:\.\d+)?)\s*(seconds?|minutes?)\.?\s*(?:Calculator:\s*(not allowed|allowed)\.?)?", source, re.I)
            if metadata:
                seconds = float(metadata[1]) * (60 if metadata[2].lower().startswith("minute") else 1)
                expected = seconds if pointer == "/time" else seconds / 60
                if pointer_get(content, pointer) != expected:
                    findings.append(finding("SOURCE_CONFIGURATION_DIFFERENCE", pointer, "The saved time does not match the source duration and units."))
                if metadata[3] and content.get("calculatorDefault") != ("not-allowed" if metadata[3].lower() == "not allowed" else "allowed"):
                    findings.append(finding("SOURCE_CONFIGURATION_DIFFERENCE", "/calculatorDefault", "The calculator setting does not match the explicit source instruction."))
                return "", findings
        if re.search(r"/answers(?:/\d+)?$", pointer):
            key = re.fullmatch(r"(?:Answer|Correct answer|Key)\s*:?\s*([A-Z](?:\s*,\s*[A-Z])*)\.?", source, re.I)
            if key:
                expected = {str(ord(letter) - ord("A") + 1) for letter in re.findall(r"[A-Z]", key[1].upper())}
                answer_pointer = pointer.rsplit("/", 1)[0] if re.search(r"/answers/\d+$", pointer) else pointer
                actual = pointer_get(content, answer_pointer)
                if not isinstance(actual, list) or not all(isinstance(value, str) for value in actual) or set(actual) != expected:
                    findings.append(finding("SOURCE_ANSWER_DIFFERENCE", pointer, "The saved answer positions do not match the supplied source letters."))
                return "", findings
        if pointer.endswith("/question/value"):
            source = re.sub(r"^\d+[.)]+\s+", "", source)
            if pointer_get(content, pointer.rsplit('/question/value',1)[0]).get('type') == 'frq':
                source = re.sub(r'^Written response:\s*', '', source, flags=re.I)
        option = re.search(r"/options/(\d+)/value(?:/value)?$", pointer)
        if option:
            letter = re.escape(chr(65 + int(option[1])))
            source = re.sub(rf"^{letter}[.)]+\s+", "", source)
        if pointer == "/directions":
            source = re.sub(r"^Directions:\s*", "", source, flags=re.I)
        if pointer.endswith("/topic"):
            source = re.sub(r"^Topic:\s*", "", source, flags=re.I)
        stimulus = re.fullmatch(r"/questions/(\d+)/stimulus", pointer)
        if stimulus:
            source = re.sub(rf"^Question\s+{int(stimulus[1]) + 1}\s+stimulus:\s*", "", source, flags=re.I)
        part = re.search(r"/parts/\d+/prompt$", pointer)
        if part:
            title = str(pointer_get(content, pointer.rsplit("/", 1)[0]).get("title", ""))
            if re.fullmatch(r"[A-Za-z]", title):
                source = re.sub(rf"^Part\s+{re.escape(title)}:\s*", "", source, flags=re.I)
        criterion = re.search(r"/criteria/(\d+)/description$", pointer)
        if criterion:
            part_pointer = pointer.split("/criteria/", 1)[0]
            title = str(pointer_get(content, part_pointer).get("title", ""))
            source = re.sub(rf"^Rubric\s+{re.escape(title)}{int(criterion[1]) + 1}:\s*", "", source, flags=re.I) if re.fullmatch(r"[A-Za-z]", title) else source
            points = re.search(r"\s+(\d+(?:\.\d+)?)\s+points?\.?$", source, re.I)
            if points:
                actual = pointer_get(content, pointer.rsplit("/", 1)[0]).get("points")
                if actual == float(points[1]):
                    source = source[:points.start()]
                else:
                    findings.append(finding("SOURCE_CONFIGURATION_DIFFERENCE", pointer.rsplit("/", 1)[0] + "/points", "The saved rubric points do not match the source criterion."))
    return source, findings


def coverage(content, manifest, snapshot):
    result = []
    for node in snapshot.get("normalized", []):
        source = source_text(node).strip()
        mappings = [m for m in manifest.get("sourceMap", []) if m.get("nodeId") == node["nodeId"]]
        # A caller may map an entire source question to its schema object.
        # Resolve explicit labels to their actual fields before comparing;
        # answer letters are schema values, not visible prose.
        resolved_mappings = []
        for mapping in mappings:
            pointer = mapping.get('targetPointer', '')
            suffix = None
            if re.search(r'/questions/\d+$', pointer):
                if re.match(r'^Topic:\s*', source, re.I):
                    suffix = '/topic'
                elif re.match(r'^(?:Answer|Correct answer|Key)\s*:', source, re.I):
                    suffix = '/answers'
                elif re.match(r'^\d+[.)]+\s+', source):
                    suffix = '/question/value'
                else:
                    choice = re.match(r'^([A-Z])[.)]+\s+', source)
                    if choice:
                        suffix = f'/options/{ord(choice[1])-65}/value/value'
                    elif re.match(r'^[A-Z] is (?:in)?correct\.', source, re.I):
                        suffix = '/explanation/value'
            resolved_mappings.append({**mapping, 'targetPointer': pointer + suffix} if suffix else mapping)
        mappings = resolved_mappings
        targets = []
        mapped = []
        for mapping in mappings:
            try:
                target = pointer_get(content, mapping["targetPointer"])
                targets.append(str(target) if isinstance(target, (str, int, float)) else " ".join(t for p, t in strings(target) if display_field(p)))
                if mapping['targetPointer'].endswith('/caption'):
                    owner = pointer_get(content, mapping['targetPointer'].rsplit('/', 1)[0])
                    if isinstance(owner, dict) and owner.get('richCaption'):
                        targets.append(' '.join(t for _, t in strings(owner['richCaption'])))
                mapped.append(mapping)
            except (KeyError, IndexError, ValueError, TypeError):
                if mapping.get('targetPointer'):
                    result.append(finding('SOURCE_TARGET_MISSING', mapping['targetPointer'],
                                          'The mapped source field is absent from the saved output.', source={'nodeId': node['nodeId']}))
        if source and targets:
            source, structured_findings = comparison_source(source, mapped, content)
            result.extend({**d, "source": {"nodeId": node["nodeId"]}} for d in structured_findings)
            target = visible(" ".join(targets))
            normalized_source = comparison_notation(source)
            normalized_target = comparison_notation(target)
            src_words = set(re.findall(r"[\w]+", normalized_source.casefold()))
            dst_words = set(re.findall(r"[\w]+", normalized_target.casefold()))
            missing = sorted(src_words - dst_words)
            src_values = set(re.findall(r"\b\d+(?:\.\d+)?\b|\b[A-Za-z]+\d+[A-Za-z0-9]*\b", normalized_source))
            dst_values = set(re.findall(r"\b\d+(?:\.\d+)?\b|\b[A-Za-z]+\d+[A-Za-z0-9]*\b", normalized_target))
            if src_values - dst_values:
                result.append(finding("SOURCE_VALUE_DIFFERENCE", mappings[0].get("targetPointer", "/"), "A source number or alphanumeric symbol may be missing or reformatted; compare with the source even when most prose matches.", source={"nodeId": node["nodeId"]}, missingValues=sorted(src_values - dst_values)[:20]))
            if missing and len(missing) / max(1, len(src_words)) > .15:
                result.append(finding("SOURCE_CONTENT_DIFFERENCE", mappings[0].get("targetPointer", "/"), "Mapped content may omit source text. This comparison is heuristic, not proof of fidelity.", source={"nodeId": node["nodeId"], "tabId": node.get("tabId")}, missingTokens=missing[:25]))
            for url in {t for p, t in strings(node) if p.endswith("/url") or p.endswith("/uri")}:
                if url not in " ".join(targets) and not any(r.get("nodeId") == node["nodeId"] and r.get("status") == "resolved" for r in manifest.get("resolutions", [])):
                    result.append(finding("SOURCE_LINK_DIFFERENCE", mappings[0].get("targetPointer", "/"), "A source link is absent from the mapped output; retain it or record a supported editorial exclusion.", source={"nodeId": node["nodeId"]}))
    owners = {}
    for binding in manifest.get("assetBindings", []):
        pointer = binding.get("targetPointer")
        if pointer in owners and owners[pointer] != binding.get("assetId"):
            result.append(finding("ASSET_POINTER_COLLISION", pointer, "Different source images use the same destination pointer."))
        owners[pointer] = binding.get("assetId")
    return result


def repair_candidates(content, manifest, snapshot):
    """Only source-backed prose null removal and unmistakable alternate math spans."""
    next_content = copy.deepcopy(content)
    repairs = []
    nodes = {n["nodeId"]: n for n in snapshot.get("normalized", [])}
    for pointer, text in strings(content):
        if not display_field(pointer) or is_code(pointer, content) or "<code" in text or "`" in text:
            continue
        mappings = [m for m in manifest.get("sourceMap", []) if pointer == m.get("targetPointer") or pointer.startswith(m.get("targetPointer", "!") + "/")]
        evidence = "\n".join(source_text(nodes.get(m.get("nodeId"), {})) for m in mappings)
        after = text
        if '\n' in evidence and r'\n' not in evidence:
            parts = re.split(r'(\$@[^$]+\$)', after)
            for i in range(0, len(parts), 2):
                candidate = re.sub(r'\\n(?!(?:eq|eg|u|abla|otin|ewcommand|ewline)\b)', '\n', parts[i])
                if candidate.strip() in evidence:
                    parts[i] = candidate
            after = ''.join(parts)
        if '\v' in text and '\v' in evidence:
            after = after.replace('\v', '<br>')
        if "\x00" in text and text.replace("\x00", "").strip() in evidence.replace("\x00", ""):
            after = after.replace("\x00", "")
        # Decode a single *extra* entity layer only when the complete decoded
        # field is already present verbatim in the source. Never turn escaped
        # literal HTML into active markup as a repair.
        decoded = html.unescape(after)
        if decoded != after and decoded.strip() in evidence and not re.search(r"</?[A-Za-z]", decoded):
            after = decoded
        for candidate in (
            re.sub(r"([A-Z] is (?:in)?correct\.)\s*\1", r"\1", after),
            re.sub(r"\b([A-D])is((?:in)?correct)\.", r"\1 is \2.", after),
        ):
            if candidate != after and candidate.strip() in evidence:
                after = candidate
        if evidence:
            def command_escape(match):
                expression=match[1]
                if match[0] not in evidence or re.search(r'\\begin\{(?:array|[pbvBV]?matrix|aligned|cases)\}', expression):
                    return match[0]
                corrected=re.sub(r'\\{2,}(?=(?:left|right)\b|\|)', lambda _: '\\', expression)
                return '$@'+corrected+'$'
            after=re.sub(r'\$@([^$]+)\$', command_escape, after)
            parts=re.split(r'(\$@[^$]+\$)',after)
            for i in range(0,len(parts),2):
                def bare_comparison(match):
                    expression=match[0]
                    return '$@'+expression+'$' if html.unescape(expression) in html.unescape(evidence) else expression
                parts[i]=re.sub(r'\b[A-Za-z]_\{[A-Za-z0-9]+\}\([A-Za-z]\)(?:&lt;|&gt;|<=|>=|<|>|=)-?\d+(?:\.\d+)?',bare_comparison,parts[i])
            after=''.join(parts)
            def math(match):
                span, expression = match[0], match[1]
                return "$@" + expression + "$" if span in evidence and re.search(r"\\(?:d?frac|sqrt|ce|qty|unit|begin|times)\b", expression) else span
            after = re.sub(r"(?<![\\$])\$(?![@$])([^$\n]+)\$(?!\$)", math, after)
        if after != text:
            parent_pointer, key = pointer.rsplit("/", 1)
            parent = pointer_get(next_content, parent_pointer) if parent_pointer else next_content
            parent[int(key) if isinstance(parent, list) else key] = after
            repairs.append({"code": "SOURCE_BACKED_REPRESENTATION", "targetPointer": pointer, "before": text, "after": after, "reason": "Source-backed representation correction; educational content remains supplied by the source.", "requiresRenderCheck": "$@" in after and after.replace("\x00", "") != text.replace("\x00", "")})
    return next_content, repairs
