"""Extension step 2: does E4 still work if only the documents that text retrievers surface get profiled?

Simulated exactly from the cached profiles and embeddings (no new LLM calls). For K in KS, the candidates of a
query are C_K(q) = top-K of BM25-text ∪ top-K of dense-text, and the profiled set is P_K = ∪_q C_K(q).
  A  batch:     profile indexes built over P_K (BM25 statistics recomputed on P_K), searched for every query.
  B  per-query: same indexes, but each query's profile runs keep only its own C_K(q), i.e. profiles act as a
                re-ranking signal over text candidates. This is the deployable variant: a new query needs at most
                |C_K(q)| profiles, and they can be cached across queries.
  R  random:    a random subset with |P_K| docs (seed 0), searched like A. Shows whether picking candidates matters.
E4 = equal-weight RRF of the two full text runs and the two (restricted) profile runs, masked like everything else.
Writes reports/lazy_profiling.md and reports/figures/fig_lazy_profiling.png.
"""
import random
from collections import Counter
import sys
from pathlib import Path

import numpy as np
from scipy.stats import ttest_rel

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from obliq.data import ROOT, load_task  # noqa: E402
from obliq.fusion import dev_split, rrf  # noqa: E402
from obliq.npeval import mean, per_query, recall  # noqa: E402
from obliq.profiles import load_profiles  # noqa: E402
from obliq.retrievers import CACHE, TOKENIZERS  # noqa: E402
from obliq.runs import load_run, mask, topk_from_scores  # noqa: E402

K_RUN = 1000
KS = [10, 20, 50, 100, 200, 500]
# Main-system components (dev-picked, see reports/e3_e4_<task>.md); gpu_min = measured full-corpus doc profiling cost.
SETUPS = {
    "math": dict(bt="bm25_text_word", dt="qwen3-0.6b_text_none", base="qwen3-0.6b_text_none",
                 variant="math-ee895b__Qwen2.5-7B-Instruct-AWQ", gpu_min=16),
    "writing": dict(bt="bm25_text_split", dt="qwen3-0.6b_text_none", base="bm25_text_split",
                    variant="writing-86bf72__Qwen2.5-7B-Instruct-AWQ", gpu_min=158),
}


def load_emb(name):
    path = CACHE / "emb" / f"{name}.npy"
    return path.with_suffix(".ids").read_text(encoding="utf-8").split("\n"), np.load(path)


def bm25_matrix(docs, queries, k1=1.5, b=0.75, epsilon=0.25):
    """queries x docs BM25 scores, the same formula as rank_bm25.BM25Okapi.get_scores (idf floor eps * mean idf,
    repeated query terms counted again) but as one sparse product: rank_bm25 loops over every doc in Python,
    which takes hours for the 19 Writing indexes this script builds."""
    from scipy.sparse import csr_matrix
    tok = TOKENIZERS["word"]
    vocab, rows, cols, vals, dl = {}, [], [], [], []
    for i, text in enumerate(docs):
        toks = tok(text)
        dl.append(len(toks))
        for t, n in Counter(toks).items():
            rows.append(i), cols.append(vocab.setdefault(t, len(vocab))), vals.append(n)
    n_docs, dl = len(docs), np.array(dl, dtype=float)
    tf = csr_matrix((np.array(vals, dtype=float), (rows, cols)), shape=(n_docs, len(vocab)))
    df = np.bincount(cols, minlength=len(vocab))
    idf = np.log(n_docs - df + 0.5) - np.log(df + 0.5)
    idf[idf < 0] = epsilon * idf.mean()
    norm = k1 * (1 - b + b * dl / dl.mean())
    w = tf.copy()
    w.data = w.data * (k1 + 1) / (w.data + np.repeat(norm, np.diff(tf.indptr))) * idf[w.indices]
    qr, qc, qv = [], [], []
    for i, text in enumerate(queries):
        for t, n in Counter(tok(text)).items():
            if t in vocab:
                qr.append(i), qc.append(vocab[t]), qv.append(n)
    qm = csr_matrix((np.array(qv, dtype=float), (qr, qc)), shape=(len(queries), len(vocab)))
    return (qm @ w.T).toarray()


class ProfileIndex:
    """BM25 (word tokenizer) and dense scores over profiles, restricted to a doc subset."""

    def __init__(self, task, setup):
        v = setup["variant"]
        self.task = task
        self.docs = load_profiles(task.name, v, "doc")
        self.queries = load_profiles(task.name, v, "query")
        tag = v.split("__")[0]
        d_ids, d_emb = load_emb(f"{task.name}_docprof_{tag}_qwen3-0.6b_L512")
        q_ids, q_emb = load_emb(f"{task.name}_qprof_{tag}_qwen3-0.6b_query_L512")
        assert set(d_ids) == set(self.docs) == set(task.corpus) and set(q_ids) == set(task.queries)
        self.d_ids, self.q_ids = d_ids, q_ids
        self.cos = q_emb @ d_emb.T  # queries x docs, embeddings are L2-normalised
        self.k_fetch = K_RUN + max((len(x) for x in task.excluded.values()), default=0)

    def runs(self, subset, per_query_keep=None):
        """(bm25 run, dense run) over docs in `subset`; per_query_keep[q] further limits each query's run."""
        ids = sorted(subset)
        bm25 = bm25_matrix([self.docs[d] for d in ids], [self.queries[q] for q in self.q_ids])
        col = {d: i for i, d in enumerate(self.d_ids)}
        cols = np.array([col[d] for d in ids])
        bm, de = {}, {}
        for r, q in enumerate(self.q_ids):
            b, c = bm25[r], self.cos[r, cols]
            if per_query_keep is not None:
                keep = np.array([d in per_query_keep[q] for d in ids])
                b, c = np.where(keep, b, -np.inf), np.where(keep, c, -np.inf)
            bm[q], de[q] = (
                {d: s for d, s in topk_from_scores(x, ids, self.k_fetch).items() if s > -np.inf} for x in (b, c))
        ex = self.task.excluded
        return mask(bm, ex, K_RUN), mask(de, ex, K_RUN)


def p_val(a, b, qids):
    """Paired t-test on the given queries, per qrels label, with +/- for the direction."""
    out = []
    for lab in a:
        x, y = [a[lab][q] for q in qids], [b[lab][q] for q in qids]
        if x == y:
            out.append("identical")
            continue
        out.append(f"{ttest_rel(x, y).pvalue:.2g}{'+' if sum(x) > sum(y) else '−'}")
    return "/".join(out)


def fmt(m):
    return "/".join(f"{v:.3f}" for v in m.values())


def run_task(name, setup):
    task = load_task(name)
    _, test = dev_split(name, task.qrels)
    test = sorted(test)
    bt, dt, base = (load_run(name, setup[k]) for k in ("bt", "dt", "base"))
    idx = ProfileIndex(task, setup)
    n_docs = len(task.corpus)

    # sanity: the full index must reproduce the saved E4 run's scores
    full_bp, full_dp = idx.runs(set(task.corpus))
    full = rrf([bt, dt, full_bp, full_dp])
    pq_full = per_query(full, task)
    pq_saved = per_query(load_run(name, "E4_RRF_all_4_k_60"), task)
    assert all(abs(pq_full[l][q] - pq_saved[l][q]) < 1e-9 for l in pq_full for q in pq_full[l]), \
        "recomputed full-corpus E4 differs from runs/<task>/E4_RRF_all_4_k_60.json"
    pq_base, pq_text = per_query(base, task), per_query(rrf([bt, dt]), task)
    lab = "/".join(pq_full)

    rank = {q: {r: [d for d, _ in sorted(run.get(q, {}).items(), key=lambda x: -x[1])] for r, run in
                (("b", bt), ("d", dt))} for q in task.queries}
    rows, curve = [], []
    for K in KS:
        cand = {q: set(rank[q]["b"][:K]) | set(rank[q]["d"][:K]) for q in task.queries}
        P = set().union(*cand.values())
        cov = np.mean([recall(list(cand[q]), task.qrels[q], len(cand[q])) for q in task.qrels])
        rnd = set(random.Random(0).sample(sorted(task.corpus), len(P)))
        pq = {}
        for v, (sub, keep) in {"A": (P, None), "B": (P, cand), "R": (rnd, None)}.items():
            bp, dp = idx.runs(sub, keep)
            pq[v] = per_query(rrf([bt, dt, bp, dp]), task)
        avg_c = np.mean([len(c) for c in cand.values()])
        rows.append(f"| {K} | {len(P)} ({len(P) / n_docs:.0%}) | {setup['gpu_min'] * len(P) / n_docs:.1f} | "
                    f"{avg_c:.0f} | {cov:.2f} | {fmt(mean(pq['A']))} | {fmt(mean(pq['B']))} | {fmt(mean(pq['R']))} | "
                    f"{fmt(mean(pq['B'], test))} | {p_val(pq['A'], pq_full, test)} | {p_val(pq['B'], pq_full, test)} | "
                    f"{p_val(pq['B'], pq_base, test)} |")
        curve.append((len(P) / n_docs, {v: mean(pq[v])[next(reversed(pq_full))] for v in pq}))
        print(rows[-1])

    lines = [f"## {name}", "",
             f"{len(task.qrels)} queries, {n_docs} docs. Cells are {lab} nDCG@10 over all queries unless marked test; "
             f"p = paired t-test on the {len(test)} test queries (dev/test split from `splits/{name}.json`), "
             f"+/− = better/worse on average. Gold recall of C_K = share of each query's gold docs inside its "
             f"candidate set. GPU-min = measured full-corpus cost ({setup['gpu_min']} GPU-min) × share profiled.", "",
             f"Reference points: full E4 (100% profiled) {fmt(mean(pq_full))} (test {fmt(mean(pq_full, test))}); "
             f"`{setup['base']}` {fmt(mean(pq_base))}; text-only RRF (0% profiled) {fmt(mean(pq_text))}.", "",
             "| K | docs profiled | GPU-min | mean C_K(q) | gold recall of C_K | A batch | B per-query | R random | "
             "B (test) | p A vs full | p B vs full | p B vs base |",
             "|---" * 12 + "|", *rows, ""]
    refs = {"full": mean(pq_full)[next(reversed(pq_full))], "base": mean(pq_base)[next(reversed(pq_full))],
            "text": mean(pq_text)[next(reversed(pq_full))]}
    return lines, curve, refs, next(reversed(pq_full))


def main():
    out = ["# Extension 2: profile only the likely candidates", "",
           "Simulated from cached profiles and embeddings (no new LLM calls); see the docstring of "
           "`scripts/run_lazy_profiling.py` for variants A (batch), B (per-query re-ranking, deployable) and "
           "R (random subset of the same size). All runs masked; nDCG in numpy (`obliq.npeval`), and the script "
           "asserts the full-corpus case reproduces the saved E4 run.", ""]
    figs = {}
    for name, setup in SETUPS.items():
        print(f"== {name}")
        lines, curve, refs, lab = run_task(name, setup)
        out += lines
        figs[name] = (curve, refs, lab)
    (ROOT / "reports" / "lazy_profiling.md").write_text("\n".join(out), encoding="utf-8")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, len(figs), figsize=(9, 3.4))
    names = {"A": "A batch", "B": "B per-query", "R": "R random subset"}
    for ax, (name, (curve, refs, lab)) in zip(axes, figs.items()):
        x = [100 * c[0] for c in curve]
        for v, style in (("A", "o-"), ("B", "s-"), ("R", "^--")):
            ax.plot(x, [c[1][v] for c in curve], style, label=names[v], ms=4)
        ax.axhline(refs["full"], color="black", lw=0.9, label="E4, all docs profiled")
        ax.axhline(refs["base"], color="grey", lw=0.9, ls=":", label="best text baseline")
        ax.set_xticks([40, 60, 80, 100])
        ax.set_xticklabels(["40%", "60%", "80%", "100%"])
        ax.set_xlabel("share of corpus profiled")
        ax.set_ylabel(f"nDCG@10 ({'pooled' if lab == 'pool' else 'gold'})")
        ax.set_title({"math": "Math", "writing": "Writing-Style"}[name])
    axes[0].legend(frameon=False, fontsize=7)
    fig.tight_layout()
    fig.savefig(ROOT / "reports" / "figures" / "fig_lazy_profiling.png", dpi=200)
    print("wrote reports/lazy_profiling.md and reports/figures/fig_lazy_profiling.png")


if __name__ == "__main__":
    main()
