"""Deterministic IR metrics. No LLM judge, no network, no extra dependencies."""
import math
from statistics import mean


def _relevant(ranked, truth):
    truth = set(truth)
    return [1.0 if item in truth else 0.0 for item in ranked]


def hit_rate(ranked, truth, k=None):
    """1.0 when at least one relevant chunk appears in the top k."""
    return 1.0 if any(_relevant(ranked[:k or len(ranked)], truth)) else 0.0


def context_precision(ranked, truth, k=None):
    """Share of retrieved chunks that are relevant (RAGAS 'context precision', non-LLM form)."""
    window = ranked[:k or len(ranked)]
    return mean(_relevant(window, truth)) if window else 0.0


def context_recall(ranked, truth, k=None):
    """Share of the ground-truth chunks that retrieval actually surfaced."""
    truth = set(truth)
    if not truth:
        return 0.0
    return len(truth & set(ranked[:k or len(ranked)])) / len(truth)


def average_precision(ranked, truth, k=None):
    """Rank-sensitive precision; rewards putting relevant evidence first."""
    truth = set(truth)
    if not truth:
        return 0.0
    hits, total = 0, 0.0
    for position, item in enumerate(ranked[:k or len(ranked)], 1):
        if item in truth:
            hits += 1
            total += hits / position
    return total / min(len(truth), k or len(ranked) or 1)


def reciprocal_rank(ranked, truth, k=None):
    truth = set(truth)
    for position, item in enumerate(ranked[:k or len(ranked)], 1):
        if item in truth:
            return 1.0 / position
    return 0.0


def ndcg(ranked, truth, k=None):
    """Binary-gain nDCG: retrieval quality discounted by rank position."""
    truth = set(truth)
    if not truth:
        return 0.0
    window = ranked[:k or len(ranked)]
    gain = sum(1.0 / math.log2(i + 1) for i, item in enumerate(window, 1) if item in truth)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(truth), len(window)) + 1))
    return gain / ideal if ideal else 0.0


def f1(precision, recall):
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def retrieval_metrics(ranked, truth, k=None):
    """Full deterministic scorecard for one retrieval, keyed by metric name."""
    k = k or len(ranked)
    precision = context_precision(ranked, truth, k)
    recall = context_recall(ranked, truth, k)
    return {f'hit_rate@{k}': hit_rate(ranked, truth, k),
            f'context_precision@{k}': precision,
            f'context_recall@{k}': recall,
            f'context_f1@{k}': f1(precision, recall),
            'mrr': reciprocal_rank(ranked, truth, k),
            'map': average_precision(ranked, truth, k),
            f'ndcg@{k}': ndcg(ranked, truth, k),
            'retrieved_count': float(len(ranked[:k]))}


def score_separation(scores, ranked, truth):
    """Mean similarity of relevant hits minus that of irrelevant ones.

    A near-zero or negative value means the embedding model is not separating
    signal from noise for this corpus, even when the ranking metrics look fine.
    """
    truth = set(truth)
    good = [s for s, item in zip(scores, ranked) if item in truth]
    bad = [s for s, item in zip(scores, ranked) if item not in truth]
    if not good or not bad:
        return None
    return mean(good) - mean(bad)


def aggregate(rows):
    """Mean each numeric metric across per-case rows; missing keys are skipped."""
    keys = list(dict.fromkeys(key for row in rows for key in row))
    summary = {}
    for key in keys:
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        if values:
            summary[key] = round(mean(values), 4)
    return summary
