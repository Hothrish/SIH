"""Runs evaluation cases through the application's own retrieval/generation path."""
import time

DEFAULT_CONTROLS = {'audience': 'general', 'tone': 'professional', 'language': 'English',
                    'content_scope': 'public', 'image_mode': 'local', 'detail_level': 'medium',
                    'objective': 'inform', 'style': 'factual', 'user_instruction': '',
                    'persistent_knowledge': True, 'retrieval_requested': True}


def run_retrieval(case, top_k=None, candidates=None):
    """Execute the production retrieval path for one case.

    Returns the selected hits (what the generator would actually see) plus the
    wider candidate ranking, so metrics can be reported at both stages.
    """
    from app.config import settings
    from app.rag import retrieve
    from app.vector_store import search_evidence

    started = time.perf_counter()
    selected = retrieve(case.user_id, case.question, case.source_ids, top_k=top_k)
    latency = time.perf_counter() - started
    pool = search_evidence(case.user_id, case.question, case.source_ids, candidates or settings.rag_candidates)
    return {'selected': selected, 'candidates': pool, 'latency_seconds': latency}


def run_generation(case, evidence, controls=None):
    """Generate an output for the retrieved evidence, mirroring /api/transform.

    Returns the rendered answer text plus the app's own citation/schema
    verification report, or an error string when the local model is unavailable.
    """
    from app.llm import generate, ModelUnavailable, OutputInvalid
    from app.render import render_text

    output_type = case.output_type or 'executive_summary'
    merged = {**DEFAULT_CONTROLS, **(controls or {}), 'retrieval_query': case.question}
    started = time.perf_counter()
    try:
        result, verification = generate(output_type, merged, evidence)
    except (ModelUnavailable, OutputInvalid) as exc:
        report = getattr(exc, 'verification', {'passed': False, 'errors': [str(exc)]})
        return {'answer': '', 'verification': report, 'error': str(exc),
                'latency_seconds': time.perf_counter() - started}
    return {'answer': render_text(result, output_type), 'result': result, 'verification': verification,
            'error': None, 'latency_seconds': time.perf_counter() - started}


def build_samples(cases, top_k=None, generate_answers=False, controls=None, on_case=None):
    """Materialize one sample per case: question, retrieved contexts, answer, ground truth."""
    samples = []
    for case in cases:
        retrieval = run_retrieval(case, top_k=top_k)
        selected = retrieval['selected']
        sample = {'case_id': case.case_id, 'question': case.question,
                  'user_id': case.user_id, 'source_ids': list(case.source_ids),
                  'retrieved_ids': [hit['evidence_id'] for hit in selected],
                  'retrieved_scores': [float(hit.get('score', 0.0)) for hit in selected],
                  'candidate_ids': [hit['evidence_id'] for hit in retrieval['candidates']],
                  'candidate_scores': [float(hit.get('score', 0.0)) for hit in retrieval['candidates']],
                  'contexts': [hit['content'] for hit in selected],
                  'ground_truth_ids': list(case.ground_truth_ids),
                  'ground_truth': case.ground_truth,
                  'retrieval_latency_seconds': round(retrieval['latency_seconds'], 3),
                  'answer': '', 'verification': None}
        if generate_answers and selected:
            generated = run_generation(case, selected, controls)
            sample.update(answer=generated['answer'], verification=generated['verification'],
                          generation_error=generated['error'],
                          generation_latency_seconds=round(generated['latency_seconds'], 3))
        samples.append(sample)
        if on_case:
            on_case(sample)
    return samples
