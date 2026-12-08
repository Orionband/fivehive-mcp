"""Explicit assessment labels and scoring rows, without prose inference."""
import re

QUESTION=re.compile(r'^Question\s+(\d+)\s*[.):]?\s*$',re.I)
PART=re.compile(r'^(?:Part\s*\(?([A-Z])\)?\s*:|\(([a-z])\))\s*(.*)$',re.I)


def frq_sections(records,render,counts,notes):
    from dataclasses import replace
    from .predraft import _strip_label
    starts=[i for i,r in enumerate(records) if QUESTION.fullmatch(r.plain.strip())]
    if not starts:return None
    scoring=next((i for i,r in enumerate(records) if r.plain.strip().casefold() in {'scoring guidelines','scoring rubric'}),len(records))
    prompts=[i for i in starts if i<scoring]
    if not prompts:return None
    questions=[]
    for a,b in zip(prompts,prompts[1:]+[scoring]):
        number=int(QUESTION.fullmatch(records[a].plain.strip())[1])
        item={'number':number,'stimulus':[],'parts':[]};part=None
        for r in records[a+1:b]:
            point=re.match(r'^P\d+\s*\((\d+)\s*points?\):\s*(.*)$',r.plain.strip(),re.I)
            if point and part is not None:
                value=render(r)
                value=value.split(':',1)[-1].strip()
                part['criteria'].append({'points':int(point[1]),'text':[value]});continue
            m=PART.match(r.plain.strip()) if r.kind=='para' else None
            if m:
                label=(m[1] or m[2]).upper()
                # Copy the remainder through the normal rich-run renderer so
                # source emphasis and baseline offsets are not flattened.
                groups=_strip_label(r.groups,re.compile(r'^(?:Part\s*\(?[A-Z]\)?\s*:|\([a-z]\))\s*(\S)',re.I))
                value=render(replace(r,groups=groups,plain=m[3]))
                part={'label':label,'prompt':[value],'criteria':[]};item['parts'].append(part)
            else:(part['prompt'] if part else item['stimulus']).append(render(r))
        questions.append(item)
    by_number={q['number']:q for q in questions}
    q=None;criterion=None
    for r in records[scoring+1:]:
        marker=QUESTION.fullmatch(r.plain.strip())
        if marker:
            q=by_number.get(int(marker[1]));criterion=None;continue
        if q is None:continue
        if r.kind=='table':
            rows=r.node.get('rows',[])
            def cell(c):return ' '.join(''.join(x.get('content','') for x in p) for p in c.get('paragraphs',[])).strip()
            header=[cell(c).casefold() for c in rows[0]] if rows else []
            if header!=['part','scoring criteria','points']:
                q['stimulus'].append(render(r));criterion=None;continue
            mapped=[]
            for ri,row in enumerate(rows[1:],1):
                if len(row)!=3:
                    notes.append(f'Scoring row {ri} has an unresolved structure; review it in the cached source rubric. It was not copied into the student prompt.')
                    continue
                label,description,points=map(cell,row)
                match=re.fullmatch(r'\(?([a-z])([ivx]*)\)?',label,re.I)
                part=next((p for p in q['parts'] if match and p['label']==match[1].upper()),None)
                if part is None or not re.fullmatch(r'\d+',points):
                    notes.append(f'Scoring row {ri} has an unresolved part or point value; review it in the cached source rubric. It was not copied into the student prompt.')
                    continue
                criterion={'points':int(points),'text':[label+' '+description]}
                part['criteria'].append(criterion)
                mapped.append({'row':ri,'question':q['number'],'part':part['label'],'criterion':len(part['criteria'])-1,'points':int(points),'text':description})
            if len(mapped)==len(rows)-1:
                counts.setdefault('_rubric_rows',{})[r.node['nodeId']]=mapped
            continue
        if r.kind=='blank':continue
        if criterion is not None:criterion['text'].append(render(r))
    # Explicit P1 (N points): rows in the prompt region are also supported.
    for q in questions:
        for part in q['parts']:
            kept=[]
            for line in part['prompt']:
                m=re.match(r'^P\d+\s*\((\d+)\s*points?\):\s*(.*)$',line,re.I)
                if m:part['criteria'].append({'points':int(m[1]),'text':[m[2]]})
                else:kept.append(line)
            part['prompt']=kept
    blocks=[]
    for q in questions:
        lines=['::: frq','stimulus:',*q['stimulus']]
        for part in q['parts']:
            lines.append('part '+part['label']+': '+(part['prompt'][0] if part['prompt'] else ''))
            lines.extend(part['prompt'][1:])
            for c in part['criteria']:
                lines.append(f'criterion ({c["points"]} points): '+c['text'][0]);lines.extend(c['text'][1:])
        lines.append(':::');blocks.append('\n'.join(lines))
    counts['frq-set']=len(blocks)
    return blocks
