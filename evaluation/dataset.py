"""Golden-set loading and, where no golden set exists, synthesis from stored evidence."""
import json
import random
from dataclasses import dataclass, field, asdict
from pathlib import Path


@dataclass
class Case:
    """One evaluation question.

    question                 retrieval query, used verbatim (bypasses build_query)
    user_id / source_ids     tenant scope; must match rows the user actually owns
    ground_truth_ids         evidence IDs a correct retrieval must surface
    ground_truth             reference answer text, for RAGAS answer-side metrics
    output_type              set to also evaluate end-to-end generation
    """
    question: str
    user_id: int
    source_ids: list[int]
    ground_truth_ids: list[str] = field(default_factory=list)
    ground_truth: str = ''
    output_type: str = ''
    case_id: str = ''

    def as_dict(self):
        return asdict(self)


def load_cases(path):
    """Read a golden set from .json (list or {"cases": [...]}) or .jsonl."""
    path = Path(path)
    text = path.read_text(encoding='utf-8')
    if path.suffix == '.jsonl':
        raw = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        loaded = json.loads(text)
        raw = loaded['cases'] if isinstance(loaded, dict) else loaded
    cases = []
    for index, item in enumerate(raw):
        allowed = {k: v for k, v in item.items() if k in Case.__dataclass_fields__}
        allowed.setdefault('case_id', f'case-{index:03d}')
        cases.append(Case(**allowed))
    if not cases:
        raise ValueError(f'No evaluation cases found in {path}')
    return cases


def save_cases(cases, path):
    Path(path).write_text(json.dumps([c.as_dict() for c in cases], indent=2, ensure_ascii=False), encoding='utf-8')
    return path


def synthesize_cases(user_id, source_ids, limit=10, seed=7):
    """Build a smoke-test golden set by sampling stored chunks.

    Each sampled chunk becomes a question ("can retrieval find the passage its
    own leading sentences came from?") with that chunk as the single ground
    truth. This measures index health, not answer quality -- replace it with a
    hand-written golden set before quoting the numbers anywhere.
    """
    from app.repository import source_evidence
    evidence = source_evidence(user_id, source_ids)
    if not evidence:
        raise ValueError('Selected sources contain no evidence to sample')
    picks = random.Random(seed).sample(evidence, min(limit, len(evidence)))
    cases = []
    for index, chunk in enumerate(picks):
        question = ' '.join(chunk['content'].split())[:300]
        cases.append(Case(question=question, user_id=user_id, source_ids=list(source_ids),
                          ground_truth_ids=[chunk['evidence_id']], ground_truth=chunk['content'],
                          case_id=f'synth-{index:03d}'))
    return cases
