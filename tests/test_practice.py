from fivehive_mcp.practice import structure_practice
from fivehive_mcp.scaffold import scaffold


def test_text_after_practice_is_flagged_across_later_headings():
    from fivehive_mcp.quality import checks
    content = {'blocks': [
        {'type': 'paragraph', 'data': {'text': 'Ordinary article body.'}},
        {'type': 'header', 'data': {'text': 'Practice Questions', 'level': 1}},
        {'type': 'questionsAddCard', 'data': {'questions': []}},
        {'type': 'paragraph', 'data': {'text': 'Leftover explanation.'}},
        {'type': 'header', 'data': {'text': 'Another heading', 'level': 1}},
        {'type': 'paragraph', 'data': {'text': 'More leftover text.'}},
    ]}
    assert [d['targetPointer'] for d in checks(content) if d['code'] == 'TEXT_AFTER_PRACTICE'] == ['/blocks/3', '/blocks/4', '/blocks/5']


def sample():
    texts=['1. Choose all even values.', 'Topic: 1.1', 'A. $@2$', 'B. $@3$', 'C. $@4$', 'D. $@5$', 'Answer: A, C', 'A is correct. Two is even.', 'B is incorrect. Three is odd.', 'C is correct. Four is even.', 'D is incorrect. Five is odd.']
    blocks=[{'id':'h','type':'header','data':{'text':'Practice Questions','level':1}}]+[{'id':str(i),'type':'paragraph','data':{'text':t}} for i,t in enumerate(texts)]
    return {'blocks':blocks}, [{'nodeId':str(i),'targetPointer':f'/blocks/{i}/data'} for i in range(len(blocks))]


def test_complete_group_preserves_choices_keys_rationales_and_source_ownership():
    content,mapping=sample()
    result,mapped,findings=structure_practice(content,mapping)
    q=result['blocks'][1]['data']['questions'][0]
    assert q['type']=='multi-answer' and q['answers']==['1','3']
    assert [o['value']['value'] for o in q['options']]==['$@2$','$@3$','$@4$','$@5$']
    assert q['explanation']['value'].count('\n\n')==3
    assert len(mapped)==len(mapping) and not findings
    assert mapped[3]['targetPointer']=='/blocks/1/data/questions/0/options/0/value/value'
    assert content['blocks'][1]['type']=='paragraph'


def test_article_questions_heading_converts_terminal_group():
    content, mapping = sample()
    content['blocks'][0]['data']['text'] = 'Article Questions'
    result, _, findings = structure_practice(content, mapping)
    assert not findings
    assert result['blocks'][-1]['type'] == 'questionsAddCard'
    question = result['blocks'][-1]['data']['questions'][0]
    assert len(question['options']) == 4
    assert question['answers'] == ['1', '3']


def test_sentence_length_source_heading_preserves_words_as_body_prose():
    sentence = 'This paragraph explains the structure of a membrane and how its components allow small nonpolar molecules to pass through the cell boundary.'
    source = {'normalized': [{'nodeId': 'body', 'kind': 'paragraph', 'style': {'namedStyleType': 'HEADING_1'}, 'runs': [{'content': sentence}]}], 'assets': []}
    content, mapping, _, findings = scaffold(source, {})
    assert content['blocks'][0]['type'] == 'paragraph'
    assert content['blocks'][0]['data']['text'] == sentence
    assert mapping[0]['nodeId'] == 'body'
    assert findings[0]['code'] == 'SOURCE_HEADING_AS_PROSE'


def test_partial_or_conflicting_group_is_never_destructively_converted():
    content,mapping=sample()
    content['blocks'][7]['data']['text']='Answer: B'
    result,mapped,findings=structure_practice(content,mapping)
    assert result==content and mapped==mapping and findings[0]['code']=='PRACTICE_KEY_CONFLICT'
    content['blocks'].pop()
    result,_,findings=structure_practice(content,mapping)
    assert result==content and findings


def test_scaffold_relocates_metadata_and_attaches_explicit_caption():
    def node(identifier,text,style='NORMAL_TEXT'):
        return {'nodeId':identifier,'kind':'paragraph','style':{'namedStyleType':style},'runs':[{'content':text}]}
    source={'normalized':[node('title','Source title','TITLE'),node('author','Written by A. Writer'),node('image',''),node('caption','Figure 1: $@x^2$ Image Source')], 'assets':[{'nodeId':'image','assetId':'original'}]}
    metadata={}
    content,mapping,bindings,_=scaffold(source,{},metadata)
    assert metadata=={'sourceTitle':'Source title','author':'A. Writer'}
    assert content['blocks'][-1]['type']=='image'
    assert content['blocks'][-1]['data']['caption']=='Figure 1: $@x^2$ Image Source'
    assert mapping[0]['manifestPointer']=='/metadata/sourceTitle'
    assert mapping[-1]['targetPointer'].endswith('/data/caption')
    assert len(bindings)==1
