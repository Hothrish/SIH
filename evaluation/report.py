"""Scoring orchestration and human-readable report formatting."""
import json
from datetime import datetime, timezone
from pathlib import Path

from evaluation.retrieval import retrieval_metrics, score_separation, aggregate


def score_samples(samples, k=None, semantic=True):
    """Attach per-case metrics to each sample and return the per-case rows."""
    rows = []
    for sample in samples:
        depth = k or len(sample['retrieved_ids']) or 1
        row = {'case_id': sample['case_id']}
        if sample['ground_truth_ids']:
            row.update(retrieval_metrics(sample['retrieved_ids'], sample['ground_truth_ids'], depth))
            pool = retrieval_metrics(sample['candidate_ids'], sample['ground_truth_ids'],
                                     len(sample['candidate_ids']) or 1)
            row['candidate_pool_recall'] = pool[f"context_recall@{len(sample['candidate_ids']) or 1}"]
            separation = score_separation(sample['candidate_scores'], sample['candidate_ids'],
                                          sample['ground_truth_ids'])
            if separation is not None:
                row['score_separation'] = round(separation, 4)
        if semantic:
            from evaluation.semantic import semantic_metrics
            row.update(semantic_metrics(sample))
        row['retrieval_latency_seconds'] = sample.get('retrieval_latency_seconds')
        if sample.get('generation_latency_seconds') is not None:
            row['generation_latency_seconds'] = sample['generation_latency_seconds']
        sample['metrics'] = row
        rows.append(row)
    return rows


def build_report(samples, rows, ragas=None, config=None):
    return {'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'case_count': len(samples),
            'config': config or {},
            'deterministic_summary': aggregate(rows),
            'ragas_summary': (ragas or {}).get('scores', {}),
            'ragas_skipped_metrics': (ragas or {}).get('skipped_metrics', []),
            'per_case': rows,
            'samples': [{k: v for k, v in s.items() if k not in {'contexts'}} for s in samples]}


def _table(title, scores):
    if not scores:
        return ''
    width = max(len(k) for k in scores)
    lines = [title, '-' * len(title)]
    lines += [f'{name.ljust(width)}  {value:.4f}' if isinstance(value, float) else f'{name.ljust(width)}  {value}'
              for name, value in scores.items()]
    return '\n'.join(lines)


def format_text(report):
    blocks = [f"NTRO retrieval evaluation - {report['case_count']} case(s) - {report['generated_at']}"]
    config = report.get('config') or {}
    if config:
        blocks.append('  '.join(f'{k}={v}' for k, v in config.items()))
    blocks.append(_table('Deterministic retrieval metrics', report['deterministic_summary']))
    if report['ragas_summary']:
        blocks.append(_table('RAGAS (local judge)', report['ragas_summary']))
    if report['ragas_skipped_metrics']:
        blocks.append('Skipped RAGAS metrics (not in installed version): '
                      + ', '.join(report['ragas_skipped_metrics']))
    weak = [r['case_id'] for r in report['per_case']
            if any(k.startswith('context_recall@') and v < 1.0 for k, v in r.items() if isinstance(v, float))]
    if weak:
        blocks.append('Cases with incomplete recall: ' + ', '.join(weak))
    return '\n\n'.join(b for b in blocks if b)


def write_report(report, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    return path
