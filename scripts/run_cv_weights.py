"""Extension step 1: are learned RRF weights better than equal weights once dev overfitting is removed?

Per-query nDCG@10 is computed once for every weight vector in the grid (a |grid| x n_queries matrix, gold and
pooled), so any resampling scheme is just indexing:
  - the original fixed dev split (sanity check: must reproduce reports/e3_e4_*.md),
  - repeated 5-fold CV (each query scored by weights that never saw it),
  - a learning curve over train fractions (tuned minus equal weights on held-out queries),
  - an oracle row (best weights chosen on all queries; upper bound, not a result).
Weights are always chosen on gold nDCG@10, as in run_profiles.py.

nDCG is computed in numpy, not ranx (ranx's pandas DLL is blocked by Smart App Control on this laptop);
the script asserts it reproduces the ranx numbers in reports/e3_e4_*.md before doing anything else.
Writes reports/cv_weights.md and reports/figures/fig_cv_learning_curve.png.
"""
import itertools
import math
import sys
from pathlib import Path

import numpy as np
from scipy.stats import ttest_rel

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from obliq.data import ROOT, load_task  # noqa: E402
from obliq.fusion import dev_split  # noqa: E402
from obliq.runs import load_run  # noqa: E402

GRID = [0, 0.5, 1, 2]  # same grid as run_profiles.tune_weights
K_RRF, CUT = 60, 10
REPEATS, FOLDS = 50, 5
FRACS, SPLITS_PER_FRAC = [0.2, 0.4, 0.6, 0.8], 200
PERMS = 10_000
NAMES = ["BM25-t", "dense-t", "BM25-p", "dense-p"]

# Components = the dev-picked ones from reports/e3_e4_<task>.md; check = (equal E4, dev-tuned E4) all-query
# nDCG@10 from that report (gold, pooled), which the numpy scorer must reproduce.
SETUPS = {
    "math": dict(task="math", base="qwen3-0.6b_text_none",
                 comp=["bm25_text_word", "qwen3-0.6b_text_none", "bm25_profile_word", "qwen3-0.6b_profile_query"],
                 check={"equal": (0.142, 0.175), "dev": (0.134, 0.171)}),
    "math_soln †": dict(task="math", base="qwen3-0.6b_text_none",
                        comp=["bm25_text_word", "qwen3-0.6b_text_none", "soln_bm25_profile_word",
                              "soln_qwen3-0.6b_profile_query"],
                        check={"equal": (0.144, 0.174), "dev": (0.162, 0.195)}),
    "writing": dict(task="writing", base="bm25_text_split",
                    comp=["bm25_text_split", "qwen3-0.6b_text_none", "bm25_profile_word", "qwen3-0.6b_profile_query"],
                    check={"equal": (0.060,), "dev": (0.098,)}),
}


def assert_masked(run, task):
    leaks = sum(len(set(docs) & task.excluded.get(q, set())) for q, docs in run.items())
    assert leaks == 0, f"{leaks} excluded docs present in run: call mask() first"


def ndcg_rows(rank_lists, qrels_list, W):
    """rank_lists: per component, the ranked doc list for one query. Returns nDCG@10 per weight vector
    (rows of W) for each qrels in qrels_list. Ties are broken by first appearance, like rrf()."""
    docs = list(dict.fromkeys(d for ranked in rank_lists for d in ranked))
    idx = {d: i for i, d in enumerate(docs)}
    R = np.zeros((len(docs), len(rank_lists)))
    for c, ranked in enumerate(rank_lists):
        for r, d in enumerate(ranked, 1):
            R[idx[d], c] = 1.0 / (K_RRF + r)
    S = R @ W.T  # docs x weights
    top = np.argsort(-S, axis=0, kind="stable")[:CUT]  # CUT x weights
    disc = 1.0 / np.log2(np.arange(2, CUT + 2))
    out = []
    for rel in qrels_list:
        gains = np.array([rel.get(d, 0) for d in docs], dtype=float)
        ideal = sorted(rel.values(), reverse=True)[:CUT]
        idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal))
        out.append((gains[top] * disc[:, None]).sum(0) / idcg)
    return out


def score_matrix(setup, W):
    """{label: (qids, matrix[weights, queries])} for gold (and pooled), plus per-query baseline scores."""
    task = load_task(setup["task"])
    runs = [load_run(task.name, n) for n in setup["comp"]]
    base = load_run(task.name, setup["base"])
    for r in runs + [base]:
        assert_masked(r, task)
    qrels = {"gold": task.qrels} | ({"pool": task.qrels_pool} if task.qrels_pool else {})
    qids = sorted(task.qrels)
    for lab, qr in qrels.items():
        assert set(qr) == set(qids), f"{lab} qrels cover different queries"
    ranked = [{q: [d for d, _ in sorted(r.get(q, {}).items(), key=lambda x: -x[1])] for q in qids} for r in runs]
    mats = {lab: np.zeros((len(W), len(qids))) for lab in qrels}
    for j, q in enumerate(qids):
        for lab, col in zip(qrels, ndcg_rows([rk[q] for rk in ranked], [qrels[l][q] for l in qrels], W)):
            mats[lab][:, j] = col
    one = np.ones((1, 1))
    base_pq = {lab: np.array([ndcg_rows([[d for d, _ in sorted(base.get(q, {}).items(), key=lambda x: -x[1])]],
                                         [qrels[lab][q]], one)[0][0] for q in qids]) for lab in qrels}
    return task, qids, mats, base_pq


def perm_test(x, y, rng):
    """Two-sided paired sign-flip randomisation test on the mean difference."""
    d = x - y
    obs = abs(d.mean())
    flips = rng.choice([-1.0, 1.0], size=(PERMS, len(d)))
    return float(((np.abs((flips * d).mean(1)) >= obs - 1e-12).sum() + 1) / (PERMS + 1))


def best(mat, cols):
    return int(np.argmax(mat[:, cols].mean(1)))


def fmt_w(w):
    return "[" + ", ".join(f"{x:g}" for x in w) + "]"


def run_setup(name, setup, W, eq, rng):
    task, qids, mats, base_pq = score_matrix(setup, W)
    labs = list(mats)
    G = mats["gold"]
    n = len(qids)
    pos = {q: i for i, q in enumerate(qids)}
    dev, test = dev_split(task.name, qids)
    dev_i, test_i = [pos[q] for q in sorted(dev)], [pos[q] for q in sorted(test)]

    # sanity: reproduce the ranx numbers in reports/e3_e4_<task>.md
    w_dev = best(G, dev_i)
    for key, wi in (("equal", eq), ("dev", w_dev)):
        got = tuple(round(float(mats[l][wi].mean()), 3) for l in labs)
        assert got == setup["check"][key], f"{name} {key}: numpy {got} != report {setup['check'][key]}"

    # repeated k-fold CV: per-query score from weights that never saw the query
    cv = {l: np.zeros((REPEATS, n)) for l in labs}
    chosen = {}
    for r in range(REPEATS):
        perm = rng.permutation(n)
        for fold in np.array_split(perm, FOLDS):
            train = np.setdiff1d(perm, fold)
            wi = best(G, train)
            chosen[wi] = chosen.get(wi, 0) + 1
            for l in labs:
                cv[l][r, fold] = mats[l][wi, fold]
    cv_pq = {l: cv[l].mean(0) for l in labs}  # per query, averaged over repeats
    cv_rep = {l: cv[l].mean(1) for l in labs}  # per repeat, mean over queries

    # learning curve: held-out (tuned - equal), random splits
    curve = []
    for frac in FRACS:
        ntr = round(frac * n)
        deltas = {l: [] for l in labs}
        for _ in range(SPLITS_PER_FRAC):
            perm = rng.permutation(n)
            tr, te = perm[:ntr], perm[ntr:]
            wi = best(G, tr)
            for l in labs:
                deltas[l].append(mats[l][wi, te].mean() - mats[l][eq, te].mean())
        curve.append((frac, ntr, {l: np.array(v) for l, v in deltas.items()}))

    oracle = best(G, np.arange(n))

    def cell(f):
        return "/".join(f(l) for l in labs)

    def p_cells(x, y):
        return cell(lambda l: f"{ttest_rel(x[l], y[l]).pvalue:.2g} ({perm_test(x[l], y[l], rng):.2g})"
                    + ("+" if x[l].mean() > y[l].mean() else "−"))

    eq_pq = {l: mats[l][eq] for l in labs}
    lab_txt = "/".join(labs)
    lines = [f"## {name}", "",
             f"{n} queries; components {', '.join(f'{a} `{c}`' for a, c in zip(NAMES, setup['comp']))}. "
             f"Cells are {lab_txt} nDCG@10 over **all** queries, except the dev-split row. "
             f"p = paired t-test (randomisation test in brackets), +/− = better/worse on average.", "",
             f"| system | nDCG@10 ({lab_txt}) | p vs equal-weight E4 | p vs `{setup['base']}` |",
             "|---|---|---|---|",
             f"| `{setup['base']}` (text baseline) | {cell(lambda l: f'{base_pq[l].mean():.3f}')} | | – |",
             f"| E4 equal weights | {cell(lambda l: f'{eq_pq[l].mean():.3f}')} | – | {p_cells(eq_pq, base_pq)} |",
             f"| E4 fixed dev split, w={fmt_w(W[w_dev])}, scored on its test 80% | "
             f"{cell(lambda l: f'{mats[l][w_dev, test_i].mean():.3f}')} "
             f"(equal on same queries: {cell(lambda l: f'{mats[l][eq, test_i].mean():.3f}')}) | | |",
             f"| **E4 {FOLDS}-fold CV weights** ({REPEATS} repeats; mean ± sd over repeats) | "
             f"{cell(lambda l: f'{cv_rep[l].mean():.3f} ± {cv_rep[l].std():.3f}')} | "
             f"{p_cells(cv_pq, eq_pq)} | {p_cells(cv_pq, base_pq)} |",
             f"| *oracle: best w on all queries, {fmt_w(W[oracle])} (upper bound, not a result)* | "
             f"{cell(lambda l: f'{mats[l][oracle].mean():.3f}')} | | |", ""]
    top = sorted(chosen.items(), key=lambda x: -x[1])[:5]
    total = REPEATS * FOLDS
    lines += ["Weights picked most often across the CV training folds (BM25-t, dense-t, BM25-p, dense-p): "
              + "; ".join(f"{fmt_w(W[w])} {c / total:.0%}" for w, c in top)
              + f"; {len(chosen)} distinct vectors in {total} folds.", "",
              f"Learning curve: held-out nDCG@10 of tuned minus equal weights ({SPLITS_PER_FRAC} random splits each).", "",
              f"| train fraction | train queries | mean Δ ({lab_txt}) | 95% interval of Δ (gold) | share of splits tuned > equal (gold) |",
              "|---|---|---|---|---|"]
    for frac, ntr, d in curve:
        g = d["gold"]
        lines.append(f"| {frac:.0%} | {ntr} | {cell(lambda l: f'{d[l].mean():+.3f}')} | "
                     f"[{np.percentile(g, 2.5):+.3f}, {np.percentile(g, 97.5):+.3f}] | {(g > 1e-12).mean():.0%} |")
    return lines + [""], curve


def main():
    W = np.array([w for w in itertools.product(GRID, repeat=4) if any(w)], dtype=float)
    eq = int(np.where((W == 1).all(1))[0][0])
    rng = np.random.default_rng(0)
    out = ["# Extension 1: cross-validated RRF weights", "",
           f"Do learned weights beat equal-weight RRF once overfitting to one small dev set is removed? Grid "
           f"w_i ∈ {GRID} per component ({len(W)} vectors), RRF k = {K_RRF}, weights always picked on **gold** nDCG@10 "
           f"of the training queries. All runs masked. Generated by `scripts/run_cv_weights.py` (seed 0). "
           f"nDCG in numpy; the script asserts it reproduces the ranx numbers in `reports/e3_e4_*.md`.", "",
           "Note: before 2026-11-04 `runs/math/E4_weighted_RRF_all_4.json` held the **soln variant** "
           "(a save-name bug in `run_profiles.py`), so the 0.162/0.195 \"dev-tuned\" Math row in `results.md` was "
           "the solution-aware system, not the main one. Fixed; see `extention/PLAN.md` step 0.", ""]
    curves = {}
    for name, setup in SETUPS.items():
        print(f"== {name}")
        lines, curves[name] = run_setup(name, setup, W, eq, rng)
        out += lines
        print("\n".join(lines))
    (ROOT / "reports" / "cv_weights.md").write_text("\n".join(out), encoding="utf-8")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pretty = {"math": "Math", "math_soln †": "Math, solution-aware profiles †", "writing": "Writing-Style"}
    fig, ax = plt.subplots(figsize=(5.5, 3.4))
    for name, curve in curves.items():
        x = [ntr for _, ntr, _ in curve]
        m = np.array([d["gold"].mean() for *_, d in curve])
        lo = np.array([np.percentile(d["gold"], 25) for *_, d in curve])
        hi = np.array([np.percentile(d["gold"], 75) for *_, d in curve])
        line, = ax.plot(x, m, marker="o", ms=4, label=pretty.get(name, name))
        ax.fill_between(x, lo, hi, alpha=0.15, color=line.get_color())
    ax.axhline(0, color="grey", lw=0.8)
    ax.set_xlabel("training queries used to pick weights")
    ax.set_ylabel("Δ nDCG@10 vs. equal weights\n(gold, held-out queries)")
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(ROOT / "reports" / "figures" / "fig_cv_learning_curve.png", dpi=200)
    print("wrote reports/cv_weights.md and reports/figures/fig_cv_learning_curve.png")


if __name__ == "__main__":
    main()
