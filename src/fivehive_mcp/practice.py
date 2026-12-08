"""Conservative conversion of fully labeled, terminal article practice sections.

No inferred keys, rubric points, missing components, or deletion on partial parses.
Ambiguous layouts remain unchanged for the author.
"""
import copy
import re
import uuid
from .quality import visible, finding


def structure_practice(content, source_map):
    blocks = content.get('blocks', [])
    start = next((i for i,b in enumerate(blocks) if b.get('type') == 'header' and re.fullmatch(r'\s*(?:Practice(?: Questions| Problems)?|Article Questions)\s*(?:<br>)?\s*', visible(b.get('data',{}).get('text','')), re.I)), None)
    if start is None:
        return content, source_map, []
    tail = blocks[start+1:]
    if any(b.get('type') != 'paragraph' for b in tail):
        return content, source_map, [finding('PRACTICE_LAYOUT_REVIEW', f'/blocks/{start}', 'Practice includes structured blocks or media; preserve it for explicit author conversion.')]
    texts = [b['data'].get('text','').removesuffix('<br>').strip() for b in tail]
    groups=[]
    for i,text in enumerate(texts):
        if re.match(r'^\d+[.)]\s+\S', visible(text)):
            groups.append([i,[]])
        if not groups:
            return content, source_map, [finding('PRACTICE_LAYOUT_REVIEW', f'/blocks/{start}', 'Practice introduction needs author comparison before conversion.')]
        groups[-1][1].append((i,text))
    questions=[]; targets={}
    buffer=lambda value:{'value':value,'files':[]}
    for _,lines in groups:
        first,stem=lines[0]
        stem=re.sub(r'^\d+[.)]\s+','',stem)
        topic='';options=[];key=None;reasons=[];model=None
        owner={first:'/question/value'}
        for offset,text in lines[1:]:
            plain=visible(text)
            match=re.fullmatch(r'Topic:\s*(.+)',plain,re.I)
            if match:topic=match[1].strip();owner[offset]='/topic';continue
            match=re.match(r'^([A-D])[.)]\s+(.+)',text)
            if match and ord(match[1])-65==len(options):
                owner[offset]=f'/options/{len(options)}/value/value';options.append({'id':str(len(options)+1),'value':buffer(match[2])});continue
            match=re.fullmatch(r'Answer:\s*([A-D](?:\s*,\s*[A-D])*)',plain,re.I)
            if match:key=[str(ord(x.upper())-64) for x in re.findall('[A-D]',match[1],re.I)];owner[offset]='/answers';continue
            if re.match(r'^[A-D] is (?:in)?correct\.',plain):reasons.append(text);owner[offset]='/explanation/value';continue
            if plain.startswith('Model answer:'):
                model=re.sub(r'^Model answer:\s*','',text);owner[offset]='/explanation/value';continue
            return content, source_map, [finding('PRACTICE_LAYOUT_REVIEW',f'/blocks/{start+1+offset}', 'Practice has unlabeled continuation content; retained unchanged instead of guessing ownership.')]
        if not topic or (options and (len(options)!=4 or key is None or len(reasons)!=4 or any(a not in [o['id'] for o in options] for a in key))) or (not options and model is None):
            return content,source_map,[finding('PRACTICE_LAYOUT_REVIEW',f'/blocks/{start}', 'Practice is missing an explicit topic, complete options/key/rationales, or a model answer; retained unchanged.')]
        if options:
            for i,reason in enumerate(reasons):
                label=re.match(r'^([A-D]) is ((?:in)?correct)\.',visible(reason))
                if not label or label[1]!=chr(65+i) or (str(i+1) in key)!=(label[2]=='correct'):
                    return content,source_map,[finding('PRACTICE_KEY_CONFLICT',f'/blocks/{start}', 'Explicit answer key and per-choice labels disagree; author resolution required.')]
        kind=('multi-answer' if len(key)>1 else 'mcq') if options else 'frq'
        if not options:stem=re.sub(r'^Written response:\s*','',stem,flags=re.I)
        q={'type':kind,'topic':topic,'question':buffer(stem),'questionInstance':buffer(stem),'content':buffer(''),'options':options,'answers':key or [],'explanation':buffer('\n\n'.join(reasons) if options else model)}
        qindex=len(questions);questions.append(q)
        for offset,suffix in owner.items():targets[start+1+offset]=f'/blocks/{start+1}/data/questions/{qindex}{suffix}'
    if not questions:return content,source_map,[]
    result=copy.deepcopy(content)
    result['blocks']=blocks[:start+1]+[{'id':'practice-'+uuid.uuid4().hex[:12],'type':'questionsAddCard','data':{'instanceId':'practice-'+uuid.uuid4().hex[:16],'questions':questions}}]
    mapped=[]
    for entry in source_map:
        match=re.match(r'^/blocks/(\d+)/',entry.get('targetPointer',''))
        mapped.append({**entry,'targetPointer':targets[int(match[1])]} if match and int(match[1]) in targets else entry)
    return result,mapped,[]
