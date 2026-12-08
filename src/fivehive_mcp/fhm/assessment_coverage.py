"""Independent source inventories and scoped copy checks for assessments.

These are review evidence, not semantic rewrites or new staging gates.
"""
import json
import re

from .lint import Finding, text_tokens, _skeleton
from .parse import parse_document


def signature(value):
    # This is a sequence of rich-text leaves, not one inline fragment.
    # Treating checkbox/image/block markers across a full draft as nested
    # Markdown links causes exponential recursive lookahead in parse_inline.
    approximate=re.fullmatch(r'\s*[~≈]\s*([+-]?\d+(?:\.\d+)?)\s*',value)
    if approximate:value='$@\\approx '+approximate[1]+'$'
    return tuple(part for line in value.splitlines() for token in text_tokens(line)
                 if (part := _skeleton([token])))


def contains_tokens(expected, actual):
    """Contiguous token sequence, never a substring of a number or formula."""
    return any(actual[i:i+len(expected)] == expected for i in range(len(actual)-len(expected)+1))


def field_text(q, item):
    target=q
    if item.get('part'):
        target=next((p for p in q.get('parts',[]) if p['label']==item['part'].upper()),{})
    field=item['field']
    if field=='criterion':
        rows=target.get('criteria',[]);i=item.get('criterion',1)-1
        return '\n'.join(v for _,v in rows[i]['text']) if 0<=i<len(rows) else ''
    if field=='choice':
        i=ord((item.get('choice') or '?').upper())-65
        return q['choices'][i]['text'] if 0<=i<len(q.get('choices',[])) else ''
    return '\n'.join(v for _,v in target.get(field,[]))


def findings(root, source, content_type, text, rubric_rows):
    if content_type not in {'mcq-set','frq-set'}:return []
    result=[];doc=parse_document(text)
    questions=[b for b in doc.blocks if b['t'] in {'question','frq'}]
    if content_type=='mcq-set':
        from .assessments import mcq_stimuli
        from collections import Counter
        reference=root/'comparison-reference.md'
        if not reference.exists():reference=root/'reference.md'
        if reference.exists():
            original=parse_document(reference.read_text(encoding='utf-8'))
            source_stimuli,draft_stimuli=mcq_stimuli(original),mcq_stimuli(doc)
            def images(q,stimuli):
                main='\n'.join(v for _,v in stimuli[id(q)]+q['stem'])
                return (Counter(re.findall(r'\[image (\d+)\]',main)),
                        [Counter(re.findall(r'\[image (\d+)\]',c['text'])) for c in q['choices']])
            old=[q for q in original.blocks if q['t']=='question']
            for i,(before,after) in enumerate(zip(old,questions),1):
                if images(before,source_stimuli)!=images(after,draft_stimuli):
                    result.append(Finding('source_warning',after['line'],f'Question {i}: source figure ownership or choice-image assignment differs. Compare this question with its cached source figures.',code='SOURCE_IMAGE_OWNERSHIP'))
    # Count explicit source question labels independently of the converter.
    # Stop at the key/rubric: duplicated labels there are not new questions.
    labels=[]
    for node in source.get('normalized',[]):
        if node.get('kind')!='paragraph':continue
        plain=''.join(r.get('content','') for r in node.get('runs',[])).strip()
        if re.fullmatch(r'(?:Answer Key(?: and Explanations)?|Scoring Guidelines|Scoring Rubric)',plain,re.I):break
        match=re.match(r'^(?:Question\s+(\d+)\s*[.):]?\s*$|(\d+)\s*[.)]\s+\S)',plain,re.I)
        if match:labels.append(int(match[1] or match[2]))
    if labels and len(labels)!=len(questions):
        result.append(Finding('source_warning',1,f'The source explicitly labels {len(labels)} questions; the draft has {len(questions)}. Review boundaries and omissions.',code='SOURCE_QUESTION_COUNT'))
    # Every non-rubric cell must remain present. Unlike a table count, this
    # catches empty replacement tables and a lost cell inside a retained table.
    draft_signature=signature(text)
    for node in source.get('normalized',[]):
        if node.get('kind')!='table' or node.get('nodeId') in rubric_rows:continue
        missing=[]
        for ri,row in enumerate(node.get('rows',[]),1):
            for ci,cell in enumerate(row,1):
                value=' '.join(''.join(r.get('content','') for r in p) for p in cell.get('paragraphs',[])).strip()
                token=signature(value)
                if token and not contains_tokens(token, draft_signature):missing.append(f'{ri}:{ci}')
        if missing:
            result.append(Finding('source_warning',1,'Source table cells are not accounted for at row:column '+', '.join(missing)+'. Compare the cached original table; formatting repairs may need review.',code='SOURCE_TABLE_CELLS'))
    path=root/'source-assignments.json'
    assignments=json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    # The newest copy replaces earlier evidence for that field. Recheck its
    # current field after any edits; unrelated fields do not invalidate it.
    latest={}
    for item in assignments:
        key=(item['question'],item['field'],item.get('part'),item.get('choice'),item.get('criterion'))
        latest[key]=item
    for item in latest.values():
        qi=item['question']-1
        actual=field_text(questions[qi],item) if 0<=qi<len(questions) else ''
        expected=signature(item['expectedText'])
        if expected and not contains_tokens(expected, signature(actual)):
            result.append(Finding('source_warning',questions[qi]['line'] if 0<=qi<len(questions) else 1,
                f'Copied source content for question {item["question"]}, {item["field"]} changed or moved out of its assigned field. Compare those source fragments.',code='SOURCE_COPY_CHANGED'))
    return result
