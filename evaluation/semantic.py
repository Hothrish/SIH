"""Embedding-based proxy metrics.

These use the app's local embedding model only -- no judge LLM -- so they run
fast and deterministically even when Ollama is down. They approximate the
RAGAS answer-side metrics and are useful as a cheap regression signal, but a
cosine score is not an entailment check: treat them as indicators, not proof.
"""
import re
from statistics import mean


def _cosine(a, b):
    return sum(x * y for x, y in zip(a, b))  # app embeddings are L2-normalized


def split_sentences(text):
    parts = re.split(r'(?<=[.!?])\s+|\n+', text or '')
    return [p.strip() for p in parts if len(p.strip()) > 15]


def _embed(texts):
    from app.embeddings import embed_documents
    return embed_documents(texts)


def answer_groundedness(answer, contexts):
    """Mean best-match similarity of each answer sentence to the retrieved contexts.

    A low value means the answer contains claims that no retrieved chunk
    supports -- the offline analogue of a RAGAS faithfulness drop.
    """
    sentences = split_sentences(answer)
    if not sentences or not contexts:
        return None
    vectors = _embed(sentences + list(contexts))
    sentence_vectors, context_vectors = vectors[:len(sentences)], vectors[len(sentences):]
    return round(mean(max(_cosine(s, c) for c in context_vectors) for s in sentence_vectors), 4)


def answer_relevance(question, answer):
    """Similarity between the question and the produced answer."""
    if not question or not answer:
        return None
    question_vector, answer_vector = _embed([question, answer])
    return round(_cosine(question_vector, answer_vector), 4)


def reference_similarity(answer, reference):
    """Similarity between the produced answer and a hand-written reference answer.

    The closest offline stand-in for 'accuracy': it needs a golden set with
    `ground_truth` text, so it is an evaluation-time metric only and cannot be
    computed for live user output, which has no reference to compare against.
    """
    if not answer or not reference:
        return None
    answer_vector, reference_vector = _embed([answer, reference])
    return round(_cosine(answer_vector, reference_vector), 4)


def context_relevance(question, contexts):
    """Mean similarity between the question and each retrieved chunk.

    Unlike the rank metrics this needs no ground truth, so it works on any
    question set and flags queries where retrieval returned only weak matches.
    """
    if not contexts:
        return None
    vectors = _embed([question] + list(contexts))
    return round(mean(_cosine(vectors[0], c) for c in vectors[1:]), 4)


def semantic_metrics(sample):
    """All embedding-only metrics available for one sample, skipping N/A ones."""
    scores = {'context_relevance': context_relevance(sample['question'], sample.get('contexts') or [])}
    if sample.get('answer'):
        scores['answer_groundedness'] = answer_groundedness(sample['answer'], sample.get('contexts') or [])
        scores['answer_relevance'] = answer_relevance(sample['question'], sample['answer'])
        scores['reference_similarity'] = reference_similarity(sample['answer'], sample.get('ground_truth'))
    verification = sample.get('verification') or {}
    if verification:
        scores['schema_and_citation_pass'] = 1.0 if verification.get('passed') else 0.0
        scores['invalid_citation_count'] = float(len(verification.get('invalid_citations') or []))
        scores['citation_count'] = float(verification.get('citation_count') or 0)
    return {k: v for k, v in scores.items() if v is not None}
