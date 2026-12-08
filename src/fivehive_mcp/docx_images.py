"""DOCX image recovery using uniquely anchored source regions."""
from io import BytesIO
from pathlib import Path
import hashlib
import json
import posixpath
import re
import unicodedata
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from PIL import Image
from .assets import MAX_SOURCE_BYTES, MAX_IMAGE_PIXELS

NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
      'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
      'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
      'v': 'urn:schemas-microsoft-com:vml',
      'mc': 'http://schemas.openxmlformats.org/markup-compatibility/2006'}


def _image_relations(element):
    if element.tag == '{'+NS['mc']+'}AlternateContent':
        selected=element.find('mc:Choice',NS)
        if selected is None: selected=element.find('mc:Fallback',NS)
        return _image_relations(selected) if selected is not None else []
    if element.tag == '{'+NS['a']+'}blip':
        value=element.get('{'+NS['r']+'}embed')
        return [value] if value else []
    if element.tag == '{'+NS['v']+'}imagedata':
        value=element.get('{'+NS['r']+'}id')
        return [value] if value else []
    return [value for child in element for value in _image_relations(child)]


def text_key(text):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', text)).strip()


def _xml(raw):
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('DOCX XML entities/DTDs are unsupported')
    return ET.fromstring(raw)


def _anchors(paragraphs, index):
    before = next((p['text'] for p in reversed(paragraphs[:index]) if p['text']), '')
    after = next((p['text'] for p in paragraphs[index + 1:] if p['text']), '')
    return before, paragraphs[index]['text'], after


def _context(paragraphs,index,radius):
    return ([p['text'] for p in paragraphs[:index] if p['text']][-radius:],
            [p['text'] for p in paragraphs[index+1:] if p['text']][:radius])


def cache_docx_images(root, snapshot, docx_path, document_id):
    """Recover only uniquely anchored figures into the existing original cache.

    A changed heading elsewhere does not replace the saved source snapshot.
    Ambiguous/changed figure neighborhoods remain unresolved, never guessed.
    """
    if document_id != snapshot.get('documentId'):
        raise ValueError('DOCX must be exported from the saved source document')
    path = Path(docx_path)
    from .docx_source import MAX_UNCOMPRESSED, MAX_MEMBERS
    if path.stat().st_size > MAX_UNCOMPRESSED:
        raise ValueError('DOCX exceeds the 200 MiB source limit')
    original = path.read_bytes()
    with ZipFile(BytesIO(original)) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_MEMBERS or sum(e.file_size for e in entries) > MAX_UNCOMPRESSED:
            raise ValueError('DOCX archive exceeds extraction limits')
        if len({e.filename for e in entries}) != len(entries):
            raise ValueError('DOCX contains duplicate archive members')
        relations = _xml(archive.read('word/_rels/document.xml.rels'))
        members = {}
        for rel in relations:
            if rel.get('TargetMode') == 'External' or not rel.get('Type', '').endswith('/image'):
                continue
            member = posixpath.normpath(posixpath.join('word', rel.get('Target', '')))
            if not member.startswith('word/media/'):
                raise ValueError('DOCX image relationship leaves word/media')
            members[rel.get('Id')] = member
        document = _xml(archive.read('word/document.xml'))
        paragraphs = []
        for p in document.findall('.//w:p', NS):
            paragraphs.append({'text': text_key(''.join(t.text or '' for t in p.findall('.//w:t', NS))),
                               'images': _image_relations(p)})
        recovered, unresolved = [], []
        for asset in snapshot.get('assets', []):
            asset_id = asset['assetId']
            target = root / 'assets' / asset_id
            if target.resolve().parent != (root / 'assets').resolve():
                raise ValueError('Invalid source asset ID')
            if target.exists():
                continue
            nodes = [n for n in snapshot.get('normalized', []) if n.get('kind') == 'paragraph' and n.get('tabId') == asset['nodeId'].split(':')[0]]
            source = [{'text': text_key(''.join(r.get('content', '') for r in n.get('runs', [])))} for n in nodes]
            indices = [i for i, n in enumerate(nodes) if n['nodeId'] == asset['nodeId']]
            candidates = []
            positions = []
            if len(indices) == 1:
                run_ids=[r['assetId'] for r in nodes[indices[0]].get('runs',[]) if r.get('kind')=='image']
                # DOCX can put several drawings in one paragraph. Use their
                # in-paragraph order only when the source has the same complete
                # run sequence; never substitute a global image ordinal.
                inline_index=run_ids.index(asset_id) if asset_id in run_ids else 0
                inline_count=len(run_ids) or 1
                anchors = _anchors(source, indices[0])
                if anchors[0] or anchors[1] or anchors[2]:
                    for i, p in enumerate(paragraphs):
                        candidate=_anchors(paragraphs,i)
                        same=(candidate[1]==anchors[1] and (not anchors[0] or candidate[0]==anchors[0])
                              and (not anchors[2] or candidate[2]==anchors[2]))
                        if len(p['images']) == inline_count and same and p['images'][inline_index] in members:
                            positions.append(i)
                    # Repeated nearest captions are common. Widen exact source
                    # context before giving up; never select by image ordinal,
                    # dimensions, or a guessed visual resemblance.
                    if len(positions)>1:
                        for radius in range(2,9):
                            before,after=_context(source,indices[0],radius)
                            matches=[]
                            for i in positions:
                                left,right=_context(paragraphs,i,radius)
                                if (not before or left[-len(before):]==before) and (not after or right[:len(after)]==after):
                                    matches.append(i)
                            if not matches:break
                            positions=matches
                            if len(positions)==1:break
                    # A uniquely anchored region may contain an ordered group
                    # of adjacent figures. Match the whole group only if both
                    # sources contain exactly the same number of figure nodes.
                    # This is local structural correspondence, not an ordinal
                    # guess across unrelated images in a whole document.
                    if len(positions)>1 and not any(paragraphs[k]['text'] for k in range(min(positions),max(positions)+1)):
                        peers=[]
                        for other in snapshot.get('assets',[]):
                            peer=[k for k,n in enumerate(nodes) if n['nodeId']==other['nodeId']]
                            if len(peer)==1 and _anchors(source,peer[0])==anchors:
                                peers.append((peer[0],other['assetId']))
                        peers.sort()
                        if len(peers)==len(positions) and len({k for k,_ in peers})==len(peers):
                            source_position=next((k for k,(_,aid) in enumerate(peers) if aid==asset_id),None)
                            if source_position is not None:positions=[positions[source_position]]
                    candidates=[members[paragraphs[i]['images'][inline_index]] for i in positions]
            candidates = list(dict.fromkeys(candidates))
            if len(candidates) > 1:
                digests = {hashlib.sha256(archive.read(member)).hexdigest() for member in candidates}
                if len(digests) == 1:
                    candidates = candidates[:1]
            if len(candidates) != 1:
                unresolved.append({'assetId': asset_id, 'code': 'DOCX_IMAGE_MAPPING_UNRESOLVED', 'matches': len(candidates)})
                continue
            image_bytes = archive.read(candidates[0])
            if len(image_bytes) > MAX_SOURCE_BYTES:
                raise ValueError('DOCX image exceeds source limit')
            with Image.open(BytesIO(image_bytes)) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValueError('DOCX image exceeds decoded pixel limit')
                image.verify()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(image_bytes)
            recovered.append({'assetId': asset_id, 'member': candidates[0], 'sha256': hashlib.sha256(image_bytes).hexdigest(), 'mapping': 'unique-surrounding-source-paragraphs'})
    report = {'documentId': document_id, 'docxSha256': hashlib.sha256(original).hexdigest(), 'recovered': recovered, 'unresolved': unresolved}
    (root / 'docx-image-backup.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report
