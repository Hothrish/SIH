# Evaluation harness

Retrieval and generation quality metrics for the RAG pipeline. Added as a
**standalone package** — no file under `app/`, `frontend/`, `scripts/` or the
existing tests was modified. Nothing in the request path imports it, so the
running application behaves exactly as before.

## Layers

| Layer | Needs | What it answers |
|---|---|---|
| **Deterministic IR** (`retrieval.py`) | nothing beyond `requirements.txt` | Did retrieval return the right chunks, in the right order? |
| **Embedding proxies** (`semantic.py`) | the app's local embedding model | Is the answer supported by, and relevant to, what was retrieved? |
| **RAGAS** (`ragas_adapter.py`) | `requirements-eval.txt` + Ollama | LLM-judged faithfulness, answer relevancy, context precision/recall |

The first two run offline and deterministically, so they work as CI regression
gates. RAGAS adds the judged metrics but is slower and non-deterministic.

## Metrics

**Deterministic retrieval** (needs `ground_truth_ids` per case):

- `hit_rate@k` — at least one relevant chunk made the cut.
- `context_precision@k` — share of retrieved chunks that are relevant. With
  `rag_top_k=6` and one relevant chunk, the ceiling is 1/6; read it as a
  context-budget waste signal, not as a failure.
- `context_recall@k` — share of relevant chunks retrieved. **The headline
  number**: anything missed here is invisible to the generator.
- `context_f1@k`, `mrr`, `map`, `ndcg@k` — rank-sensitive quality.
- `candidate_pool_recall` — recall over the full `rag_candidates` pool. If this
  is 1.0 while `context_recall@k` is low, the embedding search is fine and the
  loss is in top-k truncation or reranking — raise `RAG_TOP_K` or turn on
  `ENABLE_RERANKER` rather than changing the embedding model.
- `score_separation` — mean similarity of relevant hits minus irrelevant ones.
  Near zero means the embedding model is not discriminating on this corpus.

**Embedding proxies** (no ground truth needed):

- `context_relevance` — question-to-chunk similarity of what was retrieved.
- `answer_groundedness` — each answer sentence's best match against the
  retrieved contexts; the offline analogue of a faithfulness drop.
- `answer_relevance` — question-to-answer similarity.
- `schema_and_citation_pass`, `invalid_citation_count`, `citation_count` —
  lifted straight from the app's own `verify()` report, so hallucinated
  evidence IDs show up as a metric.

A cosine score is not an entailment check. These are indicators; RAGAS or a
human is the arbiter.

**RAGAS**: `faithfulness`, `answer_relevancy`, `context_precision`,
`context_recall` by default. Also available via `--ragas-metrics`:
`context_entity_recall`, `noise_sensitivity`, `answer_correctness`,
`semantic_similarity`.

## Local-only judging

Stock RAGAS calls hosted OpenAI models for both the judge and the embeddings.
This project pins generation to a loopback Ollama endpoint (`config.py` rejects
any non-loopback `OLLAMA_BASE_URL`) and embeddings to a local
sentence-transformers model. `ragas_adapter.py` therefore supplies its own
`BaseRagasLLM` and `BaseRagasEmbeddings` backed by `settings.ollama_model` and
`app.embeddings`, so **evaluation never sends source content off the machine**.
Metric names are resolved against whichever RAGAS version is installed, and
anything missing is reported under `ragas_skipped_metrics` instead of crashing.

Because the judge is the same small local model that wrote the answer, RAGAS
scores here are a relative regression signal, not an absolute grade. Use a
larger local model (`OLLAMA_MODEL=qwen2.5:7b`) for the judged runs when you can.

## Usage

```bash
# 1. Deterministic scorecard against a hand-written golden set
python -m evaluation.run_eval --dataset evaluation/golden_set.example.json

# 2. No golden set yet? Sample stored chunks as a smoke test and save them
python -m evaluation.run_eval --user 1 --sources 1 --synthesize 10 \
    --save-dataset evaluation/golden_set.json

# 3. End-to-end, including generation via local Ollama
python -m evaluation.run_eval --dataset evaluation/golden_set.json \
    --generate --output-type executive_summary

# 4. Add the RAGAS judge (pip install -r requirements-eval.txt first)
python -m evaluation.run_eval --dataset evaluation/golden_set.json \
    --generate --ragas

# 5. Sweep top-k to size the retrieval budget
for k in 3 6 10; do python -m evaluation.run_eval --dataset evaluation/golden_set.json --top-k $k; done
```

Console output is a summary table; the full per-case report is written to
`--report` (default `evaluation/reports/latest.json`).

## Golden set format

`.json` (a list, or `{"cases": [...]}`) or `.jsonl`:

```json
{
  "case_id": "arch-001",
  "question": "What architecture does the paper introduce?",
  "user_id": 1,
  "source_ids": [1],
  "ground_truth_ids": ["EVID-1-0000"],
  "ground_truth": "The paper introduces the Transformer, based solely on attention.",
  "output_type": "executive_summary"
}
```

`question`, `user_id` and `source_ids` are required; the rest unlock more
metrics. `user_id`/`source_ids` go through the app's normal ownership check, so
a case can only evaluate sources that user actually owns.

Find real evidence IDs for `ground_truth_ids` with:

```bash
python -c "import sqlite3;print([r[0] for r in sqlite3.connect('data/app.db').execute('select evidence_id from evidence where source_id=1')])"
```

`--synthesize` writes a starter set by turning stored chunks into questions.
That measures index health only — replace it with hand-written questions before
quoting the numbers anywhere.

## Notes

- Evaluation calls the same `app.rag.retrieve` the API uses, so it measures the
  production path including reranking and the token budget, not a reimplementation.
- It is read-only against application state apart from building the Qdrant index
  a normal request would build anyway.
- `evaluation/golden_set.example.json` is a format example only; its evidence IDs
  are placeholders and will score 0 against your database. Use
  `evaluation/golden_set.attention.json` for a real run — 9 hand-written
  questions whose `ground_truth_ids` were verified against the stored chunks of
  `AttentionIsAllYouNeed.pdf` (source 1).
- Tests: `python -m pytest tests/test_evaluation.py` (no Ollama, no RAGAS needed).
