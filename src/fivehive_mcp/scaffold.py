"""Source-preserving baseline; uncertain semantics remain for the agent to resolve."""
import html
import re
import uuid
from .quality import finding
from .practice import structure_practice


def _clean_text(value: str) -> str:
    cleaned = value.replace("\v", "\n")
    return "".join(ch for ch in cleaned if ch in "\n\t" or (ord(ch) >= 32 and ord(ch) != 127))


def runs_html(runs):
    output = []
    for index, run in enumerate(runs):
        source_text = run.get("content", "")
        # Docs terminates every paragraph with a newline. The destination
        # block already supplies that boundary; only internal breaks are HTML.
        if index == len(runs) - 1:
            source_text = source_text.removesuffix("\n")
        text = html.escape(_clean_text(source_text), quote=False).replace("\n", "<br>")
        text = re.sub(r'`([^`<>]+)`', r'<code>\1</code>', text)
        if not text:
            continue
        style = run.get("style", {})
        baseline = {'SUBSCRIPT': 'sub', 'SUPERSCRIPT': 'sup'}.get(style.get('baselineOffset'))
        if baseline:
            text = f'<{baseline}>{text}</{baseline}>'
        for field, tag in (("bold", "b"), ("italic", "i"), ("underline", "u")):
            if style.get(field):
                text = f"<{tag}>{text}</{tag}>"
        url = style.get("link", {}).get("url")
        if url and url.startswith(("https://", "http://")):
            text = f'<a href="{html.escape(url, quote=True)}">{text}</a>'
        output.append(text)
    return "".join(output)


def scaffold(snapshot, content, metadata=None, table_format='native', convert_practice=True):
    blocks, source_map, bindings, diagnostics = [], [], [], []
    list_stack = []
    for node in snapshot.get("normalized", []):
        if metadata is not None and node.get('kind') == 'paragraph' and len(blocks) < 2:
            plain = ''.join(r.get('content','') for r in node.get('runs',[])).strip()
            field = 'sourceTitle' if node.get('style',{}).get('namedStyleType') == 'TITLE' else None
            match = re.fullmatch(r'(?:Written by|Author:|By)\s+(.+)', plain, re.I)
            if match:
                field='author';plain=match[1]
            topic = re.fullmatch(r'Topic:\s*(.+)', plain, re.I)
            if topic:
                field='topic';plain=topic[1]
            if field and (not metadata.get(field) or metadata[field] == plain):
                metadata[field]=plain
                source_map.append({'nodeId':node['nodeId'],'manifestPointer':'/metadata/'+field})
                continue
        index = len(blocks)
        block_id = "b-" + uuid.uuid4().hex[:16]
        data = None
        if node.get("kind") == "paragraph":
            text = runs_html(node.get("runs", []))
            if not html.unescape(re.sub(r'<[^>]+>', '', text)).strip() and all('content' in r for r in node.get('runs', [])) and not any(a.get('nodeId') == node['nodeId'] for a in snapshot.get('assets', [])):
                # Empty source layout paragraphs/headings carry no text to port.
                # Retain explicit accounting without generating empty HTML.
                source_map.append({'nodeId': node['nodeId'], 'layoutOnly': True})
                continue
            if blocks and blocks[-1]['type'] == 'image' and re.match(r'^Figure\s+\d+[.:]', text) and not node.get('bullet'):
                blocks[-1]['data']['caption']=text.removesuffix('<br>')
                source_map.append({'nodeId':node['nodeId'],'targetPointer':f'/blocks/{len(blocks)-1}/data/caption'})
                continue
            style = node.get("style", {}).get("namedStyleType", "")
            definition = node.get("listDefinition")
            if node.get("bullet") and definition:
                level = node["bullet"].get("nestingLevel", 0)
                list_style = "unordered" if definition.get("glyphSymbol") else "ordered"
                item = {"content": text, "meta": {}, "items": []}
                if list_stack and blocks and blocks[-1]["type"] == "list" and list_stack[0]["style"] == list_style and level <= len(list_stack) and not any(a.get("nodeId") == node["nodeId"] for a in snapshot.get("assets", [])):
                    index = len(blocks) - 1
                    list_stack = list_stack[:level + 1]
                    if level > 0 and len(list_stack) == level:
                        parent = list_stack[-1]["items"][-1]
                        list_stack.append({"style": list_style, "items": parent["items"]})
                    list_stack[-1]["items"].append(item)
                    source_map.append({"nodeId": node["nodeId"], "targetPointer": f"/blocks/{index}/data"})
                    continue
                list_stack = [{"style": list_style, "items": [item]}]
                data = {"id": block_id, "type": "list", "data": {"style": list_style, "meta": {"start": definition.get("startNumber", 1)}, "items": list_stack[0]["items"]}}
                if level:
                    diagnostics.append(finding("LIST_STARTS_NESTED", f"/blocks/{index}", "Source starts at a deeper list level; baseline retains the item but hierarchy needs review.", source={"nodeId": node["nodeId"]}))
            else:
                list_stack = []
                data = {"id": block_id, "type": "header" if style.startswith("HEADING_") else "paragraph", "data": {"text": text}}
                if data["type"] == "header":
                    data["data"]["text"] = re.sub(r'</?u\b[^>]*>', '', text, flags=re.I)
                    data["data"]["level"] = min(3, int(style.split("_")[-1]))
                    plain = html.unescape(re.sub(r'<[^>]+>', '', text)).strip()
                    if len(plain) > 120 and len(plain.split()) >= 20 and re.search(r'[.!?:]$', plain):
                        # Imported Docs often applies a heading style to an
                        # entire body paragraph. Preserve all wording/mapping
                        # while presenting sentence-length prose as a paragraph.
                        data['type'] = 'paragraph'
                        data['data'].pop('level', None)
                        diagnostics.append(finding('SOURCE_HEADING_AS_PROSE', f'/blocks/{index}',
                                                   'A long sentence styled as a source heading was retained as a paragraph; verify this presentation against the source.',
                                                   source={'nodeId': node['nodeId']}, appliedRepair=True))
        elif node.get("kind") == "table":
            list_stack = []
            rows = [["\n".join("".join(_clean_text(r.get("content", "")) for r in runs).strip() for runs in cell.get("paragraphs", [])).strip() for cell in row] for row in node.get("rows", [])]
            data = {"id": block_id, "type": "table", "data": {"withHeadings": False, "content": rows}}
            if any(cell.get("rowSpan", 1) > 1 or cell.get("columnSpan", 1) > 1 for row in node.get("rows", []) for cell in row):
                diagnostics.append(finding("MERGED_TABLE_REVIEW", f"/blocks/{index}", "Source has merged cells; verify baseline table associations."))
            if any(run.get("style", {}).get(k) for row in node.get("rows", []) for cell in row for runs in cell.get("paragraphs", []) for run in runs for k in ("bold", "italic", "underline")):
                diagnostics.append(finding("TABLE_FORMATTING_REVIEW", f"/blocks/{index}", "Table cells are plain text on FiveHive; review header row (withHeadings) or convert math tables to KaTeX arrays."))
            if table_format == 'katex' and rows and all(len(row)==len(rows[0]) for row in rows):
                def cell_math(cell):
                    value=html.unescape(re.sub(r'<[^>]+>', ' ', cell)).strip()
                    if re.fullmatch(r'[+-]?\d+(?:\.\d+)?', value):return value
                    if re.fullmatch(r'\$@[^$]+\$',value):return value[2:-1]
                    value=''.join('\\'+c if c in '{}%&#_$' else c for c in value)
                    return r'\text{'+value+'}'
                array=r'\begin{array}{|'+'c|'*len(rows[0])+'}'+r'\hline '+' \\\\ \\hline '.join(' & '.join(cell_math(c) for c in row) for row in rows)+r' \\\hline\end{array}'
                data={'id':block_id,'type':'paragraph','data':{'text':'$@'+array+'$'}}
        if data:
            blocks.append(data)
            source_map.append({"nodeId": node["nodeId"], "targetPointer": f"/blocks/{index}/data"})
        else:
            diagnostics.append(finding("SOURCE_ELEMENT_NOT_SCAFFOLDED", "/blocks", "This source element needs a supported representation.", source={"nodeId": node["nodeId"]}))
        for asset in [a for a in snapshot.get("assets", []) if a.get("nodeId") == node["nodeId"]]:
            index = len(blocks)
            blocks.append({"id": "image-" + uuid.uuid4().hex[:16], "type": "image", "data": {"file": {"url": ""}, "caption": "", "alt": asset.get("description") or ""}})
            bindings.append({"assetId": asset["assetId"], "targetPointer": f"/blocks/{index}/data/file/url"})
            diagnostics.append(finding("IMAGE_PLACEMENT_REVIEW", f"/blocks/{index}", "Image retained next to its source node; verify exact inline/table placement and caption."))
    result = {**content, 'blocks': blocks}
    if not convert_practice:
        return result, source_map, bindings, diagnostics
    result, source_map, practice_findings = structure_practice(result, source_map)
    return result, source_map, bindings, diagnostics + practice_findings
