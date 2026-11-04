"""Numpy/pure-Python nDCG@k and Recall@k, same definitions as ranx (linear gain, log2 discount).

Fallback for when ranx can't be imported (Smart App Control blocks a pandas DLL on this laptop).
scripts/run_cv_weights.py and scripts/run_lazy_profiling.py check it against ranx numbers from the reports.
"""
import math

from .data import Task
from .runs import Run


def check_masked(run: Run, task: Task):
    leaks = sum(len(set(docs) & task.excluded.get(q, set())) for q, docs in run.items())
    assert leaks == 0, f"{leaks} excluded docs present in run: call mask() first"


def _ranked(docs: dict[str, float]) -> list[str]:
    return [d for d, _ in sorted(docs.items(), key=lambda x: -x[1])]


def ndcg(ranked: list[str], rel: dict[str, int], k: int = 10) -> float:
    dcg = sum(rel.get(d, 0) / math.log2(i + 2) for i, d in enumerate(ranked[:k]))
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(sorted(rel.values(), reverse=True)[:k]))
    return dcg / idcg


def recall(ranked: list[str], rel: dict[str, int], k: int = 100) -> float:
    return len(set(ranked[:k]) & set(rel)) / len(rel)


def per_query(run: Run, task: Task, metric=ndcg, k: int = 10) -> dict[str, dict[str, float]]:
    """{"gold": {qid: score}, "pool": {...}}; every judged query is scored (missing run = 0)."""
    check_masked(run, task)
    out = {}
    for label, qrels in (("gold", task.qrels), ("pool", task.qrels_pool)):
        if qrels is not None:
            out[label] = {q: metric(_ranked(run.get(q, {})), rel, k) for q, rel in qrels.items()}
    return out


def mean(pq: dict[str, dict[str, float]], qids=None) -> dict[str, float]:
    return {lab: sum(v for q, v in s.items() if qids is None or q in qids)
            / sum(1 for q in s if qids is None or q in qids) for lab, s in pq.items()}
