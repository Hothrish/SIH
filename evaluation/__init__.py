"""Offline evaluation harness for the retrieval and generation pipeline.

Read-only with respect to the application: it imports app modules but never
mutates application state beyond the vector index the normal request path
would build anyway.
"""
from evaluation.retrieval import retrieval_metrics, aggregate
from evaluation.dataset import Case, load_cases

__all__ = ['Case', 'load_cases', 'retrieval_metrics', 'aggregate']
