"""Source-copy and deterministic crop operations for the readable draft."""
import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw


def _read(path,default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def correction_fields(text,findings):
    """Complete current editable leaves, once each, for batch correction."""
    from .fhm.parse import parse_document
    doc=parse_document(text);lines=text.splitlines();fields=[];ordinal=0
    def add(label,values,fallback=None):
        ns=[n for n,_ in values]
        if ns:fields.append((min(ns),max(ns),label))
        elif fallback:fields.append((*fallback,label))
    for block in doc.blocks:
        if block['t'] in {'question','frq'}:
            ordinal+=1;name=f'Question {ordinal}'
            if block['t']=='question':
                for part in ['stem','content','explanation']:add(name+' '+part,block[part])
                for i,c in enumerate(block['choices']):
                    fields.append((c['line'],c['line']+len(c['text'].splitlines())-1,name+' choice '+chr(65+i)))
            else:
                add(name+' stimulus',block['stimulus'])
                for p in block['parts']:
                    add(name+' part '+p['label'],p['prompt'])
                    for i,c in enumerate(p['criteria'],1):add(name+' part '+p['label']+f' criterion {i}',c['text'])
        else:fields.append((block['line'],block['end'],block['t']))
    grouped={}
    for f in findings:
        if f.kind!='must_fix':continue
        match=next(((a,b,label) for a,b,label in fields if a<=f.line<=b),None)
        if match is None:
            block=next((b for b in doc.blocks if b['line']<=f.line<=b['end']),None)
            match=(block['line'],block['end'],'Question structure') if block else (max(1,f.line),max(1,f.line),'Metadata or structure')
        a,b,label=match;grouped[(a,b)]={'label':label,'start_line':a,'end_line':b,'text':'\n'.join(lines[a-1:b])}
    return [grouped[key] for key in sorted(grouped)]


def source_fragments(config,job_id=None):
    from . import port
    from .fhm.predraft import _records,inline_fhm,_native_table
    root,job=port.resolve_job(config,job_id)
    path=root/'source-fragments.json'
    if path.exists():return _read(path,[])
    source=_read(root/'source.json',{})
    records,_=_records(source,{})
    fragments=[]
    for r in records:
        if r.kind=='blank':continue
        value=(f'[image {r.image_n}]' if r.kind=='image' else _native_table(r.node,{},rich=True) if r.kind=='table' else inline_fhm(r.groups))
        fragments.append({'number':len(fragments)+1,'kind':r.kind,'text':value,'sourceNode':r.node.get('nodeId') if r.node else None})
    port._write_json(path,fragments)
    return fragments


def remember_settings(config,document_id,tab_id,time_minutes=None,allow_missing_author=False):
    from . import port
    if time_minutes is not None and (type(time_minutes) not in (float,int) or not 0<time_minutes<=1440):
        raise port.PortError('Duration must be between zero and 1440 minutes.')
    path=config.data_dir/'source-settings.json'
    settings=_read(path,{})
    settings[document_id+'|'+tab_id]={'time_minutes':time_minutes,'allow_missing_author':bool(allow_missing_author)}
    path.parent.mkdir(parents=True,exist_ok=True);port._write_json(path,settings)
    return 'Saved the user-supplied settings for this document tab. New ports will reuse them.'


def source_settings(config,snapshot):
    tabs=snapshot.get('tabs',[])
    if len(tabs)!=1:return {}
    return _read(config.data_dir/'source-settings.json',{}).get(snapshot.get('documentId','')+'|'+tabs[0]['tabId'],{})


def read_fragments(config,job_id=None,start=1,end=None):
    values=source_fragments(config,job_id)
    return '\n\n'.join(f'{f["number"]}. [{f["kind"]}] {f["text"]}' for f in values[max(0,start-1):end or start+39])


def copy_fragments(config,job_id,assignments):
    from . import port
    from .fhm.parse import parse_document
    root,job=port.resolve_job(config,job_id);text=(root/'draft.md').read_text(encoding='utf-8')
    lines=text.splitlines();doc=parse_document(text)
    questions=[b for b in doc.blocks if b['t'] in {'question','frq'}]
    source=source_fragments(config,job_id);edits=[];evidence=[]
    for item in assignments:
        qi=item['question']-1
        if not 0<=qi<len(questions):raise port.PortError('Choose an existing question number; nothing was copied.')
        first,last=item['source_start'],item['source_end']
        if not 1<=first<=last<=len(source):raise port.PortError('Choose an existing inclusive source-fragment range; nothing was copied.')
        q=questions[qi];field=item['field'];target=q;marker=field+':'
        if item.get('part'):
            target=next((p for p in q.get('parts',[]) if p['label']==item['part'].upper()),None)
            if target is None:raise port.PortError('That question has no such part; nothing was copied.')
        if field=='criterion':
            ci=item.get('criterion',1)-1
            if not 0<=ci<len(target.get('criteria',[])):raise port.PortError('Choose an existing criterion; nothing was copied.')
            target=target['criteria'][ci];values=target['text'];marker=lines[target['line']-1].split(':',1)[0]+':'
        elif field=='choice':
            letter=(item.get('choice') or '').upper()
            if len(letter)!=1 or letter not in 'ABCDEFGHIJ':raise port.PortError('Specify the target choice letter; nothing was copied.')
            ci=ord(letter)-65
            if not 0<=ci<len(q.get('choices',[])):raise port.PortError('Choose an existing choice letter; nothing was copied.')
            choice=q['choices'][ci];values=[(choice['line'],choice['text'])]
            marker='- ['+('x' if choice['correct'] else ' ')+']'
        elif field in {'stem','content','explanation','stimulus','prompt'}:
            values=target.get(field,[])
            if field=='prompt':marker='part '+target['label']+':'
        else:raise port.PortError('Use stem, content, explanation, stimulus, prompt, choice or criterion.')
        value='\n\n'.join(f['text'] for f in source[first-1:last]);expected=value
        if values:
            a,b=min(n for n,_ in values),max(n for n,_ in values)
            if field in {'choice','criterion','prompt'}:
                if field=='choice':
                    b=a+len(choice['text'].splitlines())-1
                # Indented continuations cannot become part/criterion/block
                # markers when the supplied text spans multiple fragments.
                # Escape field-control markers, retaining real table/image
                # lines as renderable content inside the assigned field.
                parts=value.splitlines()
                for i in range(1,len(parts)):
                    if re.match(r'^(?::::|part\s+\w+\s*:|criterion\b|(?:stimulus|prompt|stem|content|explanation|model answer|topic):)',parts[i],re.I):
                        parts[i]='\\'+parts[i]
                value='\n  '.join(parts)
                value=marker+' '+value
        else:
            line=next((n for n in range(q['line'],q['end']) if lines[n-1].strip()==marker),None)
            if line is None:
                a=b=q['end'];value=marker+'\n'+value+'\n:::'
            else:a=b=line;value=marker+'\n'+value
        edits.append({'start_line':a,'end_line':b,'new_text':value})
        evidence.append({**item,'sourceNodes':[f['sourceNode'] for f in source[first-1:last]],'copiedText':value,'expectedText':expected})
    result=port.replace_lines(config,job_id,edits)
    existing=_read(root/'source-assignments.json',[]);existing.extend(evidence)
    port._write_json(root/'source-assignments.json',existing)
    port._record(root,port.resolve_job(config,job_id)[1],'source-copied',assignments=len(evidence))
    return result


def derived_assets(root):
    return _read(root/'derived-assets.json',[])


def covered_originals(text,registry):
    from .fhm.parse import parse_document
    qs=[b for b in parse_document(text).blocks if b['t']=='question']
    covered=set()
    for parent in {e['parent'] for e in registry}:
        entries=[e for e in registry if e['parent']==parent and e.get('verified') and e.get('replacesParent')]
        owners={e['question'] for e in entries}
        if len(owners)!=1:continue
        qi=next(iter(owners))-1
        if not 0<=qi<len(qs):continue
        q=qs[qi]
        valid=[e for e in entries if ord(e['choice'])-65<len(q['choices']) and
               f'[image {e["n"]}]' in q['choices'][ord(e['choice'])-65]['text'] and
               Path(e['localPath']).is_file() and hashlib.sha256(Path(e['localPath']).read_bytes()).hexdigest()==e.get('outputHash')]
        if {e['choice'] for e in valid}=={chr(65+i) for i in range(len(q['choices']))} and q['choices']:
            covered.add(parent)
    return covered


def crop_choices(config,job_id,crops):
    from . import port
    root,job=port.resolve_job(config,job_id);source=_read(root/'source.json',{})
    originals={i['n']:i for i in port._source_images(source)}
    assets={a['assetId']:a for a in source['assets']};existing=derived_assets(root)
    outputs=[];prepared=[]
    if not 1<=len(crops)<=40:raise port.PortError('Crop between one and forty choices in a batch.')
    if len({(c['question'],c['choice'].upper()) for c in crops})!=len(crops):raise port.PortError('Each question choice can have only one crop in a batch.')
    for item in crops:
        original=originals.get(item['image'])
        if not original:raise port.PortError('Choose an original source image number.')
        a=dict(assets[original['assetId']]);a['_imageDir']=source.get('imageDir')
        data=port._source_bytes(root,a);digest=hashlib.sha256(data).hexdigest()
        box=item['box'];choice=item['choice'].upper()
        if len(box)!=4 or any(type(v)is not int for v in box) or choice not in 'ABCDEFGHIJ' or len(choice)!=1:
            raise port.PortError('Each crop needs four integer pixel coordinates and one choice letter.')
        with Image.open(BytesIO(data)) as image:
            left,top,right,bottom=box
            if not (0<=left<right<=image.width and 0<=top<bottom<=image.height):raise port.PortError('A crop rectangle leaves its source image or has no area.')
            region=image.crop(tuple(box));buffer=BytesIO();region.save(buffer,'PNG')
        identity=hashlib.sha256(json.dumps([digest,box,item['question'],choice]).encode()).hexdigest()
        old=next((x for x in existing if x['identity']==identity),None)
        n=old['n'] if old else max([*originals,*[x['n'] for x in existing],*[x['n'] for x in prepared]],default=0)+1
        local=root/'derived-images'/f'{identity}.png'
        entry=old or {'n':n,'assetId':'crop.'+identity[:24],'identity':identity,'parent':item['image'],'parentHash':digest,'box':box,
                     'question':item['question'],'choice':choice,'localPath':str(local),'verified':False}
        entry['outputHash']=hashlib.sha256(buffer.getvalue()).hexdigest()
        prepared.append(entry);outputs.append((entry,buffer.getvalue()))
    # Validate the entire batch before saving any derived file.
    for entry,data in outputs:
        path=Path(entry['localPath']);path.parent.mkdir(exist_ok=True);path.write_bytes(data)
        if not any(x['identity']==entry['identity'] for x in existing):existing.append(entry)
    port._write_json(root/'derived-assets.json',existing)
    thumbnails=[]
    for entry,_ in outputs:
        with Image.open(entry['localPath']) as image:
            image.thumbnail((480,360));thumbnails.append((entry,image.copy().convert('RGB')))
    sheet=Image.new('RGB',(500,max(1,len(thumbnails))*400),'white');draw=ImageDraw.Draw(sheet)
    for i,(entry,image) in enumerate(thumbnails):
        draw.text((10,i*400+5),f'Question {entry["question"]} — choice {entry["choice"]}',fill='black');sheet.paste(image,(10,i*400+32))
    path=root/'choice-crops.png';sheet.save(path)
    port._record(root,job,'choices-cropped',count=len(outputs))
    return {'contactSheet':str(path),'crops':[{'image':e['n'],'question':e['question'],'choice':e['choice'],'path':e['localPath']} for e,_ in outputs],
            'next':'Inspect the contact sheet and original for clipped labels/content, then confirm_choice_crops. Originals are still in the draft.'}


def confirm_crops(config,job_id,numbers,reason,replace_parent=False):
    from . import port
    from .fhm.parse import parse_document
    root,job=port.resolve_job(config,job_id);registry=derived_assets(root)
    if not reason.strip():raise port.PortError('Explain the visual check against the original.')
    entries=[e for e in registry if e['n'] in numbers]
    if set(numbers)!={e['n'] for e in entries}:raise port.PortError('Choose existing crop image numbers.')
    text=(root/'draft.md').read_text(encoding='utf-8');doc=parse_document(text);qs=[b for b in doc.blocks if b['t']=='question'];lines=text.splitlines();edits=[]
    for e in entries:
        if not 1<=e['question']<=len(qs):raise port.PortError('A crop points to a missing question.')
        q=qs[e['question']-1];ci=ord(e['choice'])-65
        if ci>=len(q['choices']):raise port.PortError('Create the source choices before attaching their crops.')
        c=q['choices'][ci];end=c['line']+len(c['text'].splitlines())-1
        original='\n'.join(lines[c['line']-1:end])
        # Keep all continuation text. Replace only this crop's parent and its
        # previous attachment, including inline image markers.
        replacement=re.sub(r'\[image (?:'+str(e['parent'])+'|'+str(e['n'])+r')\]', '', original).rstrip()+f'\n  [image {e["n"]}]'
        edits.append({'start_line':c['line'],'end_line':end,'new_text':replacement})
        e['verified']=True;e['reviewReason']=reason
    if replace_parent:
        for parent in {e['parent'] for e in entries}:
            group=[e for e in registry if e['parent']==parent and e.get('verified')]
            owners={e['question'] for e in group}
            if len(owners)!=1:raise port.PortError('Parent replacement requires one complete question choice group.')
            q=qs[next(iter(owners))-1]
            if {e['choice'] for e in group}!={chr(65+i) for i in range(len(q['choices']))}:
                raise port.PortError('Verify all source choices before replacing the bundled figure.')
            for n,value in q['stem']+q['content']:
                if value.strip()==f'[image {parent}]':edits.append({'start_line':n,'end_line':n,'new_text':''})
            for e in group:e['replacesParent']=True
    result=port.replace_lines(config,job_id,edits);port._write_json(root/'derived-assets.json',registry)
    return {**result,'message':'Verified crops attached to their source choices. Run the local check after completing the set.'}
