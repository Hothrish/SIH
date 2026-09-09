"""Wires RAGAS to this project's local-only models.

RAGAS defaults to hosted OpenAI models for both the judge LLM and the
embeddings. That is incompatible with this codebase, which pins generation to a
loopback Ollama endpoint and embeddings to a local sentence-transformers model.
The adapters below keep the judge on the same local stack, so evaluation never
sends source content off the machine.
"""
import asyncio
import json

import requests


class RagasUnavailable(RuntimeError):
    pass


def _require_ragas():
    try:
        import ragas  # noqa: F401
    except ImportError as exc:
        raise RagasUnavailable(
            'RAGAS is not installed. Install the optional evaluation extras:\n'
            '    pip install -r requirements-eval.txt') from exc
    return ragas


def _ollama_chat(messages, temperature, stop=None):
    """Plain-text completion from local Ollama, reusing the app's transport rules."""
    from app.config import settings
    options = {'temperature': temperature, 'num_ctx': settings.ollama_num_ctx,
               'num_predict': settings.ollama_num_predict}
    if stop:
        options['stop'] = list(stop)
    payload = {'model': settings.ollama_model, 'stream': False, 'messages': messages, 'options': options}
    with requests.Session() as session:
        session.trust_env = False
        response = session.post(settings.ollama_base_url.rstrip('/') + '/api/chat', json=payload,
                                timeout=settings.ollama_timeout_seconds, allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError('Local Ollama rejected the evaluation request')
        return response.json()['message']['content']


def local_judge_llm():
    """A RAGAS LLM backed by the same local Ollama model the app generates with."""
    _require_ragas()
    from langchain_core.outputs import Generation, LLMResult
    from ragas.llms.base import BaseRagasLLM

    class OllamaJudge(BaseRagasLLM):
        def generate_text(self, prompt, n=1, temperature=None, stop=None, callbacks=None):
            text = prompt.to_string() if hasattr(prompt, 'to_string') else str(prompt)
            # Judging is a scoring task; stay deterministic unless RAGAS asks otherwise.
            heat = 0.0 if temperature is None else temperature
            generations = [Generation(text=_ollama_chat([{'role': 'user', 'content': text}], heat, stop))
                           for _ in range(max(1, n))]
            return LLMResult(generations=[generations])

        async def agenerate_text(self, prompt, n=1, temperature=None, stop=None, callbacks=None):
            return await asyncio.to_thread(self.generate_text, prompt, n, temperature, stop, callbacks)

        def is_finished(self, response):
            return True

    return OllamaJudge()


def local_embeddings():
    """A RAGAS embeddings object backed by the app's sentence-transformers model."""
    _require_ragas()
    from ragas.embeddings.base import BaseRagasEmbeddings
    from app.embeddings import embed_documents, embed_query

    class LocalEmbeddings(BaseRagasEmbeddings):
        def embed_query(self, text):
            return embed_query(text)

        def embed_documents(self, texts):
            return embed_documents(list(texts))

        async def aembed_query(self, text):
            return await asyncio.to_thread(self.embed_query, text)

        async def aembed_documents(self, texts):
            return await asyncio.to_thread(self.embed_documents, texts)

    return LocalEmbeddings()


# Modern RAGAS class names first, then the 0.1-era module-level instances.
METRIC_ALIASES = {
    'faithfulness': ('Faithfulness', 'faithfulness'),
    'answer_relevancy': ('ResponseRelevancy', 'AnswerRelevancy', 'answer_relevancy'),
    'context_precision': ('LLMContextPrecisionWithReference', 'ContextPrecision', 'context_precision'),
    'context_recall': ('LLMContextRecall', 'ContextRecall', 'context_recall'),
    'context_entity_recall': ('ContextEntityRecall', 'context_entity_recall'),
    'noise_sensitivity': ('NoiseSensitivityRelevant', 'NoiseSensitivity'),
    'answer_correctness': ('AnswerCorrectness', 'answer_correctness'),
    'semantic_similarity': ('SemanticSimilarity', 'answer_similarity'),
}

DEFAULT_METRICS = ('faithfulness', 'answer_relevancy', 'context_precision', 'context_recall')


def _metric_objects(names, judge, embeddings):
    """Resolve metric names against whichever RAGAS version is installed."""
    from ragas import metrics as available
    resolved, missing = [], []
    for name in names:
        found = next((getattr(available, alias) for alias in METRIC_ALIASES.get(name, (name,))
                      if hasattr(available, alias)), None)
        if found is None:
            missing.append(name)
            continue
        metric = found() if isinstance(found, type) else found
        for attribute, value in (('llm', judge), ('embeddings', embeddings)):
            if hasattr(metric, attribute):
                try:
                    setattr(metric, attribute, value)
                except (AttributeError, ValueError):
                    pass
        resolved.append(metric)
    return resolved, missing


def _build_dataset(samples):
    """Build whichever dataset object the installed RAGAS expects."""
    try:
        from ragas import EvaluationDataset, SingleTurnSample
        return EvaluationDataset(samples=[
            SingleTurnSample(user_input=s['question'], retrieved_contexts=list(s['contexts']),
                             response=s.get('answer') or '', reference=s.get('ground_truth') or '')
            for s in samples])
    except ImportError:
        from datasets import Dataset
        return Dataset.from_dict({'question': [s['question'] for s in samples],
                                  'contexts': [list(s['contexts']) for s in samples],
                                  'answer': [s.get('answer') or '' for s in samples],
                                  'ground_truth': [s.get('ground_truth') or '' for s in samples]})


def _result_to_dict(result):
    for accessor in (dict, lambda r: r.to_pandas().mean(numeric_only=True).to_dict()):
        try:
            scores = accessor(result)
            return {k: round(float(v), 4) for k, v in scores.items() if isinstance(v, (int, float))}
        except (TypeError, ValueError, AttributeError):
            continue
    return json.loads(json.dumps(result, default=str))


def evaluate_samples(samples, metric_names=DEFAULT_METRICS):
    """Score samples with RAGAS using the local judge.

    Every sample needs question/contexts; answer-side metrics additionally need
    `answer`, and reference-based metrics need `ground_truth`.
    """
    _require_ragas()
    from ragas import evaluate

    usable = [s for s in samples if s.get('contexts')]
    if not usable:
        raise RagasUnavailable('No sample retrieved any context; nothing for RAGAS to score')

    judge, embeddings = local_judge_llm(), local_embeddings()
    metrics, missing = _metric_objects(metric_names, judge, embeddings)
    if not metrics:
        raise RagasUnavailable(f'None of the requested metrics exist in the installed RAGAS: {list(metric_names)}')

    result = evaluate(_build_dataset(usable), metrics=metrics, llm=judge, embeddings=embeddings)
    return {'scores': _result_to_dict(result), 'skipped_metrics': missing, 'sample_count': len(usable)}
