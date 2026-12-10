import json
from collections import Counter
from pathlib import Path


def test_balanced_fixture_labels_are_scoped_and_cover_each_category():
    data = json.loads((Path(__file__).resolve().parents[1] / 'evals/retrieval-balanced-v2.json').read_text(encoding='utf-8'))
    docs = {doc['id']: doc for doc in data['documents']}
    assert len(docs) == len(data['documents'])
    assert len({case['id'] for case in data['cases']}) == len(data['cases'])
    for split in ('development', 'challenge'):
        cases = [case for case in data['cases'] if case['split'] == split]
        assert Counter(case['category'] for case in cases) == {
            category: 2 for category in ('direct', 'paraphrase', 'identifier', 'multi_hop', 'unanswerable', 'conflict')
        }
        for case in cases:
            assert all(label in docs and docs[label]['split'] == split for label in case['relevant'])
            assert bool(case.get('should_abstain')) == (case['category'] in {'unanswerable', 'conflict'})
