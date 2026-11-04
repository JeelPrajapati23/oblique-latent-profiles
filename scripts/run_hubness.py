"""Extension step 3: do hub profiles (generic, near-duplicate profiles that sit close to everything) crowd out
gold docs, and does hubness reduction on the dense-profile index fix it?

Only the dense-profile index changes; BM25-text, dense-text and BM25-profile stay as in the main system, and E4 is
the equal-weight RRF of all four. Configurations (cosine on the cached Qwen3 profile embeddings):
  none             main system (sanity: must reproduce runs/<task>/E4_RRF_all_4_k_60.json)
  center           subtract the mean doc-profile vector from docs and queries, re-normalise
  csls_doc k       2 cos(q, d) - r_d, r_d = mean cos of d to its k nearest *doc* profiles (uses no queries)
  csls_query k     2 cos(q, d) - r_d, r_d = mean cos of d to its k nearest *query* profiles (uses the query set,
                   no labels: transductive, labelled as such)
(The CSLS query term r_q is constant per query, so it doesn't change rankings and is left out.)
One configuration is picked on dev gold nDCG@10 of E4; it is tested on the test split vs main E4 and vs the text
baseline. Hub analysis: N_10(d) = number of queries whose dense-profile top 10 contains d.
Writes reports/hubness.md.
"""
import sys
from pathlib import Path

import numpy as np
from scipy.stats import skew, ttest_rel

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from obliq.data import ROOT, load_task  # noqa: E402
from obliq.fusion import dev_split, rrf  # noqa: E402
from obliq.npeval import mean, per_query  # noqa: E402
from obliq.retrievers import CACHE  # noqa: E402
from obliq.runs import load_run, mask, topk_from_scores  # noqa: E402

K_RUN = 1000
KS = [5, 10, 20, 50]
SETUPS = {
    "math": dict(bt="bm25_text_word", dt="qwen3-0.6b_text_none", bp="bm25_profile_word",
                 dp="qwen3-0.6b_profile_query", base="qwen3-0.6b_text_none", tag="math-ee895b"),
    "writing": dict(bt="bm25_text_split", dt="qwen3-0.6b_text_none", bp="bm25_profile_word",
                    dp="qwen3-0.6b_profile_query", base="bm25_text_split", tag="writing-86bf72"),
}


def load_emb(name):
    path = CACHE / "emb" / f"{name}.npy"
    return path.with_suffix(".ids").read_text(encoding="utf-8").split("\n"), np.load(path).astype(np.float64)


def knn_mean(a, b, k, same=False, chunk=2048):
    """For each row of a: mean cosine to its k nearest rows of b (excluding itself when a is b)."""
    out = np.empty(len(a))
    for s in range(0, len(a), chunk):
        sim = a[s:s + chunk] @ b.T
        if same:
            sim[np.arange(len(sim)), np.arange(s, s + len(sim))] = -np.inf
        out[s:s + chunk] = np.sort(np.partition(sim, -k, axis=1)[:, -k:], axis=1).mean(1)
    return out


def score_matrices(d_emb, q_emb):
    """{config name: queries x docs score matrix}."""
    cos = q_emb @ d_emb.T
    out = {"none": cos}
    mu = d_emb.mean(0)
    dc, qc = d_emb - mu, q_emb - mu
    dc /= np.linalg.norm(dc, axis=1, keepdims=True)
    qc /= np.linalg.norm(qc, axis=1, keepdims=True)
    out["center"] = qc @ dc.T
    for k in KS:
        out[f"csls_doc k={k}"] = 2 * cos - knn_mean(d_emb, d_emb, k, same=True)[None, :]
        out[f"csls_query k={k}"] = 2 * cos - knn_mean(d_emb, q_emb, k)[None, :]
    return out


def to_run(S, q_ids, d_ids, task):
    k_fetch = K_RUN + max((len(x) for x in task.excluded.values()), default=0)
    return mask({q: topk_from_scores(S[r], d_ids, k_fetch) for r, q in enumerate(q_ids)}, task.excluded, K_RUN)


def hub_stats(run, task, k=10):
    """Skewness of N_k, max N_k, and share of docs never in any top k (anti-hubs)."""
    n = {d: 0 for d in task.corpus}
    for docs in run.values():
        for d, _ in sorted(docs.items(), key=lambda x: -x[1])[:k]:
            n[d] += 1
    v = np.array(list(n.values()))
    return f"{skew(v):.1f} | {v.max()} | {(v == 0).mean():.0%}"


def p_val(a, b, qids):
    out = []
    for lab in a:
        x, y = [a[lab][q] for q in qids], [b[lab][q] for q in qids]
        out.append("identical" if x == y else f"{ttest_rel(x, y).pvalue:.2g}{'+' if sum(x) > sum(y) else '−'}")
    return "/".join(out)


def fmt(m):
    return "/".join(f"{v:.3f}" for v in m.values())


def run_task(name, s):
    task = load_task(name)
    dev, test = dev_split(name, task.qrels)
    dev, test = sorted(dev), sorted(test)
    bt, dt, bp, base = (load_run(name, s[k]) for k in ("bt", "dt", "bp", "base"))
    d_ids, d_emb = load_emb(f"{name}_docprof_{s['tag']}_qwen3-0.6b_L512")
    q_ids, q_emb = load_emb(f"{name}_qprof_{s['tag']}_qwen3-0.6b_query_L512")

    rows = {}
    for cfg, S in score_matrices(d_emb, q_emb).items():
        dp = to_run(S, q_ids, d_ids, task)
        rows[cfg] = dict(dp=dp, pq_dp=per_query(dp, task), pq_e4=per_query(rrf([bt, dt, bp, dp]), task))
        print(cfg, fmt(mean(rows[cfg]["pq_e4"])))

    saved = per_query(load_run(name, "E4_RRF_all_4_k_60"), task)
    main = rows["none"]["pq_e4"]
    assert all(abs(main[l][q] - saved[l][q]) < 1e-9 for l in main for q in main[l]), \
        "config 'none' doesn't reproduce the saved E4 run"
    assert per_query(load_run(name, s["dp"]), task) == rows["none"]["pq_dp"], "dense-p run differs from saved"

    picked = max(rows, key=lambda c: mean(rows[c]["pq_e4"], dev)["gold"])
    pq_base = per_query(base, task)
    lab = "/".join(main)
    lines = [f"## {name}", "",
             f"Cells are {lab} nDCG@10. dense-p = the dense-profile index alone (E3), E4 = RRF of all four. "
             f"p = paired t-test on the {len(test)} test queries, +/− = better/worse on average. "
             f"Hub columns use dense-p's top 10: skewness of N_10, the largest N_10, share of docs in no query's top 10.",
             "", f"Text baseline `{s['base']}`: {fmt(mean(pq_base))} (test {fmt(mean(pq_base, test))}).", "",
             "| config | dense-p | E4 | E4 dev | E4 test | p E4 vs main E4 | p E4 vs baseline | "
             "N_10 skew | max N_10 | never in top 10 |",
             "|---" * 10 + "|"]
    for cfg, r in rows.items():
        mark = " ← picked on dev" if cfg == picked else ""
        lines.append(f"| {cfg}{mark} | {fmt(mean(r['pq_dp']))} | {fmt(mean(r['pq_e4']))} | "
                     f"{fmt(mean(r['pq_e4'], dev))} | {fmt(mean(r['pq_e4'], test))} | "
                     f"{'–' if cfg == 'none' else p_val(r['pq_e4'], main, test)} | {p_val(r['pq_e4'], pq_base, test)} | "
                     f"{hub_stats(r['dp'], task)} |")
    pk = rows[picked]["pq_e4"]
    last = list(pk)[-1]
    better = sum(pk[last][q] > main[last][q] + 1e-12 for q in test)
    worse = sum(pk[last][q] < main[last][q] - 1e-12 for q in test)
    lines += ["", f"Picked on dev: **{picked}**. On test vs main E4 ({last}): {better} queries better, "
                  f"{worse} worse, {len(test) - better - worse} tied.", ""]
    return lines


def main():
    out = ["# Extension 3: hubness reduction on the dense-profile index", "",
           "See the docstring of `scripts/run_hubness.py` for the configurations. All runs masked; nDCG in numpy "
           "(`obliq.npeval`); config `none` is asserted to reproduce the saved main E4 run. "
           "`csls_query` uses the (unlabelled) query set, so it is transductive.", ""]
    for name, s in SETUPS.items():
        print(f"== {name}")
        out += run_task(name, s)
    (ROOT / "reports" / "hubness.md").write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    main()
