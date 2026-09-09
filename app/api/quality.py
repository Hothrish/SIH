"""Retrieval/generation quality scores for a saved output.

Only metrics that can be computed without a hand-labelled answer key are
exposed here: grounding, focus and evidence match, plus the citation counts the
generator already verified. Rank metrics (recall, MRR, nDCG) and answer
accuracy need a golden set, so they stay in the offline harness under
evaluation/ and are never guessed at here.

Like app.diagnostics, this returns numbers only. No source-derived text, no
model output and no evidence content ever leaves through this route.
"""
from fastapi import APIRouter, Depends, HTTPException

from app.api.assets import owned_asset
from app.limits import processing_slot
from app.repository import source_evidence
from app.security import current_user
from app.utils import audit

import json

router = APIRouter()

# Bands calibrated on the offline harness runs; see evaluation/README.md.
# Wording stays constructive at every level: a lower score describes broader
# sourcing to check, never a verdict that the output is bad.
BANDS = {
    'grounding': (0.75, 0.62),
    'focus': (0.78, 0.65),
    'evidence_match': (0.72, 0.60),
}

COPY = {
    'grounding': {
        'label': 'Evidence grounding',
        'help': 'How closely each sentence tracks the evidence that was retrieved.',
        'strong': 'Closely tracks your sources — each part lines up with retrieved evidence.',
        'solid': 'Well supported by your sources, with some wording drawn more broadly.',
        'broad': 'Written at a broader level than any single passage — a good moment to skim the citations below.',
    },
    'focus': {
        'label': 'Answer focus',
        'help': 'How directly the output addresses the retrieval query behind it.',
        'strong': 'Stays tightly on the topic you asked for.',
        'solid': 'Covers your topic and adds useful surrounding context.',
        'broad': 'Takes a wide-angle view of your topic, so it carries more background than a narrow answer would.',
    },
    'evidence_match': {
        'label': 'Evidence match',
        'help': 'How closely the retrieved passages match the query.',
        'strong': 'Retrieval found passages that match your topic closely.',
        'solid': 'Retrieval found solid matches plus supporting context.',
        'broad': 'Retrieval cast a wider net, so the output rests on more of the document than a single passage.',
    },
}


def band_for(key, value):
    strong, solid = BANDS[key]
    return 'strong' if value >= strong else 'solid' if value >= solid else 'broad'


def metric(key, value):
    copy = COPY[key]
    band = band_for(key, value)
    return {'key': key, 'label': copy['label'], 'value': value, 'percent': round(value * 100),
            'band': band, 'help': copy['help'], 'message': copy[band]}


def quality_report(asset_id, user_id):
    row = owned_asset(asset_id, user_id)
    meta = json.loads(row['metadata_json'])
    evidence_ids = meta.get('evidence_ids') or []
    verification = meta.get('verification') or {}
    answer = meta.get('rendered_text') or ''
    query = meta.get('retrieval_query_used') or ''

    # Ownership is re-checked inside source_evidence; never widen this scope.
    source_ids = json.loads(row['source_ids'])
    wanted = set(evidence_ids)
    contexts = [e['content'] for e in source_evidence(user_id, source_ids) if e['evidence_id'] in wanted]

    from evaluation.semantic import answer_groundedness, answer_relevance, context_relevance

    metrics = []
    if answer and contexts:
        grounding = answer_groundedness(answer, contexts)
        if grounding is not None:
            metrics.append(metric('grounding', grounding))
    if query and answer:
        focus = answer_relevance(query, answer)
        if focus is not None:
            metrics.append(metric('focus', focus))
    if query and contexts:
        match = context_relevance(query, contexts)
        if match is not None:
            metrics.append(metric('evidence_match', match))

    citations = int(verification.get('citation_count') or 0)
    invalid = len(verification.get('invalid_citations') or [])
    facts = {'evidence_used': len(contexts), 'citations': citations, 'invalid_citations': invalid,
             'citations_valid': invalid == 0 and bool(verification.get('passed'))}
    if facts['citations_valid']:
        facts['citation_message'] = (f'All {citations} citation IDs point to real evidence from your sources.'
                                     if citations else 'Structure checks passed.')
    else:
        facts['citation_message'] = 'Some citation IDs need a look before you share this.'

    audit(user_id, 'asset.quality', 'asset', asset_id, {'metric_count': len(metrics)})
    return {'asset_id': asset_id, 'route': meta.get('route'), 'metrics': metrics, 'facts': facts,
            'scope': 'retrieval_and_grounding_only',
            'note': 'Scores compare your output against the evidence retrieved for it. '
                    'They do not confirm factual accuracy — review the citations before sharing.'}


@router.get('/{asset_id}', dependencies=[Depends(processing_slot)])
def asset_quality(asset_id: int, user=Depends(current_user)):
    try:
        return quality_report(asset_id, user['id'])
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, 'Quality scoring is unavailable; check the local embedding model.') from None
