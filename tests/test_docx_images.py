from io import BytesIO
from zipfile import ZipFile
from PIL import Image
import pytest
from fivehive_mcp.docx_images import cache_docx_images


def fixture(tmp_path, duplicate=False):
    image = BytesIO()
    Image.new('RGB', (2, 3), 'red').save(image, 'PNG')
    path = tmp_path / 'source.docx'
    paragraph = '<w:p><w:r><a:blip r:embed="r1"/></w:r></w:p>'
    fragment = '<w:p><w:r><w:t>Before figure</w:t></w:r></w:p>'+paragraph+'<w:p><w:r><w:t>After figure</w:t></w:r></w:p>'
    with ZipFile(path, 'w') as z:
        z.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'+fragment*(2 if duplicate else 1)+'</w:document>')
        z.writestr('word/_rels/document.xml.rels', '<Relationships><Relationship Id="r1" Type="example/image" Target="media/original.png"/></Relationships>')
        z.writestr('word/media/original.png', image.getvalue())
    snapshot = {'documentId': 'doc', 'assets': [{'assetId': 'figure', 'nodeId': 't.0:1'}], 'normalized': [
        {'kind': 'paragraph', 'tabId': 't.0', 'nodeId': 't.0:0', 'runs': [{'content': 'Before figure\n'}]},
        {'kind': 'paragraph', 'tabId': 't.0', 'nodeId': 't.0:1', 'runs': []},
        {'kind': 'paragraph', 'tabId': 't.0', 'nodeId': 't.0:2', 'runs': [{'content': 'After figure\n'}]}]}
    return path, snapshot, image.getvalue()


@pytest.mark.parametrize('duplicate', [False, True])
def test_recovers_original_bytes_by_context_and_reuses_cache(tmp_path, duplicate):
    path, snapshot, original = fixture(tmp_path, duplicate)
    report = cache_docx_images(tmp_path, snapshot, path, 'doc')
    assert len(report['recovered']) == 1 and not report['unresolved']
    assert (tmp_path / 'assets/figure').read_bytes() == original
    assert not cache_docx_images(tmp_path, snapshot, path, 'doc')['recovered']


def test_changed_context_is_unresolved_and_wrong_document_rejected(tmp_path):
    path, snapshot, _ = fixture(tmp_path)
    with pytest.raises(ValueError, match='saved source document'):
        cache_docx_images(tmp_path, snapshot, path, 'different')
    snapshot['normalized'][0]['runs'][0]['content'] = 'Changed neighborhood'
    report = cache_docx_images(tmp_path, snapshot, path, 'doc')
    assert not report['recovered'] and len(report['unresolved']) == 1
    assert not (tmp_path / 'assets/figure').exists()


def test_repeated_nearest_anchors_use_wider_exact_source_context(tmp_path):
    path,snapshot,original=fixture(tmp_path)
    other=BytesIO();Image.new('RGB',(2,3),'blue').save(other,'PNG')
    with ZipFile(path) as z:members={n:z.read(n) for n in z.namelist()}
    xml=members['word/document.xml'].decode()
    body=xml[xml.index('<w:p>'):xml.index('</w:document>')]
    first='<w:p><w:r><w:t>First section</w:t></w:r></w:p>'+body
    second='<w:p><w:r><w:t>Second section</w:t></w:r></w:p>'+body.replace('r:embed="r1"','r:embed="r2"')
    members['word/document.xml']=(xml[:xml.index('<w:p>')]+first+second+'</w:document>').encode()
    members['word/_rels/document.xml.rels']=members['word/_rels/document.xml.rels'].replace(b'</Relationships>',b'<Relationship Id="r2" Type="example/image" Target="media/other.png"/></Relationships>')
    members['word/media/other.png']=other.getvalue()
    with ZipFile(path,'w') as z:
        for n,value in members.items():z.writestr(n,value)
    snapshot['normalized'].insert(0,{'kind':'paragraph','tabId':'t.0','nodeId':'t.0:heading','runs':[{'content':'Second section'}]})
    report=cache_docx_images(tmp_path,snapshot,path,'doc')
    assert not report['unresolved']
    assert (tmp_path/'assets/figure').read_bytes()==other.getvalue()


@pytest.mark.parametrize('complete_source',[True,False])
def test_adjacent_figure_group_is_matched_by_its_unique_source_region(tmp_path,complete_source):
    path,snapshot,original=fixture(tmp_path)
    other=BytesIO();Image.new('RGB',(2,3),'blue').save(other,'PNG')
    with ZipFile(path) as z:members={n:z.read(n) for n in z.namelist()}
    figure=b'<w:p><w:r><a:blip r:embed="r1"/></w:r></w:p>'
    members['word/document.xml']=members['word/document.xml'].replace(figure,figure+figure.replace(b'r1',b'r2'))
    members['word/_rels/document.xml.rels']=members['word/_rels/document.xml.rels'].replace(b'</Relationships>',b'<Relationship Id="r2" Type="example/image" Target="media/other.png"/></Relationships>')
    members['word/media/other.png']=other.getvalue()
    with ZipFile(path,'w') as z:
        for n,value in members.items():z.writestr(n,value)
    if complete_source:
        snapshot['normalized'].insert(2,{'kind':'paragraph','tabId':'t.0','nodeId':'t.0:second','runs':[]})
        snapshot['assets'].append({'assetId':'second','nodeId':'t.0:second'})
    result=cache_docx_images(tmp_path,snapshot,path,'doc')
    if not complete_source:
        assert result['unresolved'] and not (tmp_path/'assets/figure').exists()
        return
    assert not result['unresolved']
    assert (tmp_path/'assets/figure').read_bytes()==original
    assert (tmp_path/'assets/second').read_bytes()==other.getvalue()


def test_tab_end_does_not_require_end_of_whole_export(tmp_path):
    path,snapshot,original=fixture(tmp_path)
    snapshot['normalized'].pop()  # This selected tab ends after its figure.
    result=cache_docx_images(tmp_path,snapshot,path,'doc')
    assert not result['unresolved']
    assert (tmp_path/'assets/figure').read_bytes()==original


def test_multiple_inline_figures_in_one_paragraph_use_run_order(tmp_path):
    path,snapshot,original=fixture(tmp_path)
    other=BytesIO();Image.new('RGB',(3,2),'blue').save(other,'PNG')
    with ZipFile(path) as z:members={n:z.read(n) for n in z.namelist()}
    members['word/document.xml']=members['word/document.xml'].replace(
        b'<a:blip r:embed="r1"/>',b'<a:blip r:embed="r1"/><a:blip r:embed="r2"/>')
    members['word/_rels/document.xml.rels']=members['word/_rels/document.xml.rels'].replace(
        b'</Relationships>',b'<Relationship Id="r2" Type="example/image" Target="media/other.png"/></Relationships>')
    members['word/media/other.png']=other.getvalue()
    with ZipFile(path,'w') as z:
        for n,value in members.items():z.writestr(n,value)
    snapshot['assets'].append({'assetId':'second','nodeId':'t.0:1'})
    snapshot['normalized'][1]['runs']=[{'kind':'image','assetId':x} for x in ['figure','second']]
    report=cache_docx_images(tmp_path,snapshot,path,'doc')
    assert not report['unresolved']
    assert (tmp_path/'assets/figure').read_bytes()==original
    assert (tmp_path/'assets/second').read_bytes()==other.getvalue()


def test_legacy_vml_image_is_recovered_from_docx(tmp_path):
    path,snapshot,original=fixture(tmp_path)
    with ZipFile(path) as z:members={n:z.read(n) for n in z.namelist()}
    members['word/document.xml']=members['word/document.xml'].replace(
        b'<a:blip r:embed="r1"/>',b'<v:imagedata xmlns:v="urn:schemas-microsoft-com:vml" r:id="r1"/>')
    with ZipFile(path,'w') as z:
        for n,value in members.items():z.writestr(n,value)
    assert not cache_docx_images(tmp_path,snapshot,path,'doc')['unresolved']
    assert (tmp_path/'assets/figure').read_bytes()==original
