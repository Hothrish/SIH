import json

from app.db import db


def make_asset(client, user, source_id, *, evidence_ids=None, verification=None, query='attention mechanism'):
    meta = {'route': 'RAG', 'retrieval_query_used': query,
            'rendered_text': 'The system uses attention to process sequences. Evaluation found improved translation quality.',
            'evidence_ids': evidence_ids if evidence_ids is not None else [f'EVID-{source_id}-0000'],
            'verification': verification or {'passed': True, 'invalid_citations': [], 'citation_count': 2},
            'result': {'title': 'x'}, 'controls': {}}
    with db() as con:
        cur = con.execute('INSERT INTO assets(user_id,source_ids,output_type,path,metadata_json) VALUES(?,?,?,?,?)',
                          (client.users[user], json.dumps([source_id]), 'executive_summary', 'x.md',
                           json.dumps(meta)))
        return cur.lastrowid


def test_quality_requires_authentication(client, source):
    asset_id = make_asset(client, 'alice', source)
    assert client.get(f'/api/quality/{asset_id}').status_code == 401


def test_quality_scores_own_asset(client, source):
    asset_id = make_asset(client, 'alice', source)
    response = client.get(f'/api/quality/{asset_id}', headers=client.headers_for('alice'))
    assert response.status_code == 200
    body = response.json()
    assert body['asset_id'] == asset_id
    assert body['facts']['citations_valid'] is True
    assert body['facts']['evidence_used'] == 1
    keys = {m['key'] for m in body['metrics']}
    assert keys == {'grounding', 'focus', 'evidence_match'}
    for metric in body['metrics']:
        assert 0.0 <= metric['value'] <= 1.0
        assert metric['band'] in {'strong', 'solid', 'broad'}
        assert metric['message'] and metric['label']


def test_quality_never_returns_source_text(client, source):
    """Diagnostics must not become an evidence-exfiltration path."""
    asset_id = make_asset(client, 'alice', source)
    body = client.get(f'/api/quality/{asset_id}', headers=client.headers_for('alice')).json()
    blob = json.dumps(body)
    for leaked in ('Transformer', 'attention to process', 'Research note'):
        assert leaked not in blob


def test_quality_rejects_other_users_asset(client, source):
    asset_id = make_asset(client, 'alice', source)
    assert client.get(f'/api/quality/{asset_id}', headers=client.headers_for('bob')).status_code == 404


def test_quality_missing_asset(client):
    assert client.get('/api/quality/4242', headers=client.headers_for('alice')).status_code == 404


def test_quality_omits_metrics_without_a_query(client, source):
    """DIRECT-route outputs have no retrieval query; query-based metrics are dropped, not faked."""
    asset_id = make_asset(client, 'alice', source, query='')
    body = client.get(f'/api/quality/{asset_id}', headers=client.headers_for('alice')).json()
    assert {m['key'] for m in body['metrics']} == {'grounding'}


def test_quality_flags_invalid_citations_without_claiming_pass(client, source):
    bad = {'passed': False, 'invalid_citations': ['EVID-9-9999'], 'citation_count': 3}
    asset_id = make_asset(client, 'alice', source, verification=bad)
    facts = client.get(f'/api/quality/{asset_id}', headers=client.headers_for('alice')).json()['facts']
    assert facts['citations_valid'] is False
    assert facts['invalid_citations'] == 1
    assert 'need a look' in facts['citation_message']


def test_quality_writes_audit_event(client, source):
    asset_id = make_asset(client, 'alice', source)
    client.get(f'/api/quality/{asset_id}', headers=client.headers_for('alice'))
    with db() as con:
        row = con.execute("SELECT user_id,object_id FROM audit_events WHERE action='asset.quality'").fetchone()
    assert row and row['user_id'] == client.users['alice'] and row['object_id'] == str(asset_id)
