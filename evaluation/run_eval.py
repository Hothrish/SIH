"""CLI entry point: python -m evaluation.run_eval

Examples
    # deterministic retrieval scorecard against a hand-written golden set
    python -m evaluation.run_eval --dataset evaluation/golden_set.example.json

    # smoke test with no golden set: sample stored chunks for user 1, source 1
    python -m evaluation.run_eval --user 1 --sources 1 --synthesize 10

    # full RAGAS run (needs Ollama running and requirements-eval.txt installed)
    python -m evaluation.run_eval --dataset evaluation/golden_set.example.json --ragas --generate
"""
import argparse
import sys

from evaluation.dataset import load_cases, save_cases, synthesize_cases
from evaluation.pipeline import build_samples
from evaluation.report import build_report, format_text, score_samples, write_report


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog='evaluation.run_eval', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dataset', help='golden set (.json or .jsonl)')
    parser.add_argument('--user', type=int, help='user id, when synthesizing cases')
    parser.add_argument('--sources', type=int, nargs='+', help='source ids, when synthesizing cases')
    parser.add_argument('--synthesize', type=int, metavar='N',
                        help='sample N stored chunks as cases instead of loading a dataset')
    parser.add_argument('--save-dataset', help='write the synthesized cases here for hand editing')
    parser.add_argument('--top-k', type=int, help='override RAG_TOP_K for this run')
    parser.add_argument('--generate', action='store_true',
                        help='also generate outputs via local Ollama (enables answer-side metrics)')
    parser.add_argument('--output-type', default='executive_summary', help='output type used with --generate')
    parser.add_argument('--ragas', action='store_true', help='additionally score with RAGAS')
    parser.add_argument('--ragas-metrics', nargs='+', help='override the default RAGAS metric set')
    parser.add_argument('--no-semantic', action='store_true', help='skip embedding-based proxy metrics')
    parser.add_argument('--report', default='evaluation/reports/latest.json', help='where to write the JSON report')
    return parser.parse_args(argv)


def resolve_cases(args):
    if args.dataset:
        return load_cases(args.dataset)
    if not (args.user and args.sources and args.synthesize):
        raise SystemExit('Provide --dataset, or --user/--sources/--synthesize to build a smoke-test set')
    cases = synthesize_cases(args.user, args.sources, args.synthesize)
    if args.save_dataset:
        save_cases(cases, args.save_dataset)
        print(f'Wrote {len(cases)} synthesized cases to {args.save_dataset}')
    return cases


def main(argv=None):
    args = parse_args(argv)
    cases = resolve_cases(args)
    for case in cases:
        case.output_type = case.output_type or args.output_type

    print(f'Running {len(cases)} case(s)...', file=sys.stderr)
    samples = build_samples(cases, top_k=args.top_k, generate_answers=args.generate,
                            on_case=lambda s: print(f"  {s['case_id']}: {len(s['retrieved_ids'])} chunk(s)",
                                                    file=sys.stderr))
    rows = score_samples(samples, k=args.top_k, semantic=not args.no_semantic)

    ragas_result = None
    if args.ragas:
        from evaluation.ragas_adapter import DEFAULT_METRICS, RagasUnavailable, evaluate_samples
        try:
            ragas_result = evaluate_samples(samples, args.ragas_metrics or DEFAULT_METRICS)
        except RagasUnavailable as exc:
            print(f'RAGAS skipped: {exc}', file=sys.stderr)

    config = {'top_k': args.top_k or 'settings.rag_top_k', 'generated_answers': args.generate,
              'ragas': bool(ragas_result), 'dataset': args.dataset or 'synthesized'}
    report = build_report(samples, rows, ragas_result, config)
    print(format_text(report))
    print(f'\nFull report: {write_report(report, args.report)}')
    # Release the local Qdrant handle the way the app's lifespan does.
    from app.vector_store import close_client
    close_client()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
