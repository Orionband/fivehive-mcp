from fivehive_mcp.quality import coverage


def test_script_notation_normalization_still_detects_missing_exponent():
    from fivehive_mcp.quality import comparison_notation
    assert comparison_notation('x²+t₁') == comparison_notation(r'x^{2}+t_1')
    assert comparison_notation('x²') != comparison_notation('x')
    assert comparison_notation('C6H12O6') == comparison_notation(r'\ce{C6H12O6}')
    assert comparison_notation('C6H12O6') != comparison_notation(r'\ce{C6H10O6}')


def test_whole_question_mapping_resolves_labels_without_hiding_wrong_key():
    content = {'questions': [{'type': 'mcq', 'topic': 'Vector functions',
                             'question': {'value': 'Find the speed.'},
                             'answers': ['2'], 'options': [{'value': {'value': 'Four'}}, {'value': {'value': 'Five'}}]}]}
    texts = ['1. Find the speed.', 'Topic: Vector functions', 'Answer: B', 'A.) Four', 'B.) Five']
    snapshot = {'normalized': [{'nodeId': str(i), 'kind': 'paragraph', 'runs': [{'content': text}]} for i, text in enumerate(texts)]}
    manifest = {'sourceMap': [{'nodeId': str(i), 'targetPointer': '/questions/0'} for i in range(len(texts))]}
    assert not coverage(content, manifest, snapshot)
    content['questions'][0]['answers'] = ['1']
    assert any(d['code'] == 'SOURCE_ANSWER_DIFFERENCE' for d in coverage(content, manifest, snapshot))
    content['questions'][0]['question']['value'] = 'Missing stem'
    assert any(d['code'] == 'SOURCE_CONTENT_DIFFERENCE' for d in coverage(content, manifest, snapshot))
