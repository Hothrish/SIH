import json

import pytest

from evaluation.dataset import Case, load_cases, synthesize_cases
from evaluation.report import build_report, format_text, score_samples
from evaluation.retrieval import aggregate, ndcg, reciprocal_rank, retrieval_metrics, score_separation

RANKED = ['EVID-1-0002', 'EVID-1-0000', 'EVID-1-0005']
TRUTH = ['EVID-1-0000', 'EVID-1-0009']


def test_retrieval_metrics_match_hand_computed_values():
    scores = retrieval_metrics(RANKED, TRUTH, 3)
    assert scores['hit_rate@3'] == 1.0
    assert scores['context_precision@3'] == pytest.approx(1 / 3)
    assert scores['context_recall@3'] == 0.5
    assert scores['mrr'] == 0.5
    assert scores['map'] == pytest.approx(0.25)


def test_perfect_and_empty_rankings():
    perfect = retrieval_metrics(TRUTH, TRUTH, 2)
    assert perfect['context_precision@2'] == 1.0 and perfect['context_recall@2'] == 1.0
    assert perfect['ndcg@2'] == pytest.approx(1.0)
    missed = retrieval_metrics(['EVID-1-0007'], TRUTH, 1)
    assert missed['hit_rate@1'] == 0.0 and missed['mrr'] == 0.0 and missed['ndcg@1'] == 0.0


def test_ndcg_rewards_higher_placement():
    assert ndcg(['a', 'x', 'y'], ['a'], 3) > ndcg(['x', 'y', 'a'], ['a'], 3)
    assert reciprocal_rank(['x', 'y', 'a'], ['a']) == pytest.approx(1 / 3)


def test_score_separation_needs_both_classes():
    assert score_separation([0.9, 0.2], ['a', 'b'], ['a']) == pytest.approx(0.7)
    assert score_separation([0.9], ['a'], ['a']) is None


def test_aggregate_skips_non_numeric_and_missing_keys():
    summary = aggregate([{'case_id': 'a', 'mrr': 1.0}, {'case_id': 'b', 'mrr': 0.0, 'map': 0.5}])
    assert summary == {'mrr': 0.5, 'map': 0.5}


def test_load_cases_from_json_and_jsonl(tmp_path):
    payload = [{'question': 'q', 'user_id': 1, 'source_ids': [1], 'ground_truth_ids': ['EVID-1-0000'],
                'unknown_field': 'ignored'}]
    as_json = tmp_path / 'cases.json'
    as_json.write_text(json.dumps({'cases': payload}), encoding='utf-8')
    as_jsonl = tmp_path / 'cases.jsonl'
    as_jsonl.write_text(json.dumps(payload[0]), encoding='utf-8')
    for path in (as_json, as_jsonl):
        cases = load_cases(path)
        assert len(cases) == 1 and cases[0].question == 'q' and cases[0].case_id == 'case-000'


def test_load_cases_rejects_empty_set(tmp_path):
    empty = tmp_path / 'empty.json'
    empty.write_text('[]', encoding='utf-8')
    with pytest.raises(ValueError):
        load_cases(empty)


def test_scoring_and_report_without_embeddings():
    samples = [{'case_id': 'c1', 'question': 'what is reported?', 'retrieved_ids': RANKED,
                'retrieved_scores': [0.8, 0.7, 0.1], 'candidate_ids': RANKED + ['EVID-1-0009'],
                'candidate_scores': [0.8, 0.7, 0.1, 0.6], 'contexts': ['chunk text'],
                'ground_truth_ids': TRUTH, 'ground_truth': 'reference', 'answer': '',
                'verification': {'passed': True, 'invalid_citations': [], 'citation_count': 2},
                'retrieval_latency_seconds': 0.01}]
    rows = score_samples(samples, k=3, semantic=False)
    assert rows[0]['candidate_pool_recall'] == 1.0
    assert rows[0]['score_separation'] == pytest.approx(0.2)
    report = build_report(samples, rows, config={'top_k': 3})
    assert report['case_count'] == 1
    assert 'Deterministic retrieval metrics' in format_text(report)
    assert 'c1' in format_text(report)  # incomplete recall is called out


def test_synthesize_cases_uses_stored_evidence(client, source):
    cases = synthesize_cases(client.users['alice'], [source], limit=3)
    assert cases and all(isinstance(c, Case) for c in cases)
    for case in cases:
        assert case.question and case.ground_truth_ids and case.source_ids == [source]


def test_synthesize_rejects_sources_without_evidence(client):
    with pytest.raises(Exception):
        synthesize_cases(client.users['alice'], [9999], limit=1)
