# Extension plan: going beyond E1–E5 (written 2026-11-04)

Deadline: mid-November 2026 (~10 days). Budget: laptop CPU + Kaggle 2× T4 (~30 GPU-h/week).
All rules from `CLAUDE.md` still hold: mask every run, gold and pooled for Math, tune on dev / never on test,
paired test at p < 0.05, cache every LLM output, free open models only.

Order of work: **0 → 1 → 2 → 3 → (4) → 5**. Steps 0–3 and 5 are local and need no GPU.

---

## 0. Fix the weighted-E4 run bug (prerequisite, ~30 min), found 2026-11-04

**What's wrong.** `scripts/run_profiles.py` saves each run under `n.split(" w=")[0]`. For the soln variant the
name is `"E4 weighted RRF all 4 w=[…] [soln variant]"`, so cutting at `" w="` also drops the `[soln variant]` tag.
The soln-variant weighted run then **overwrote** the main one in `runs/math/E4_weighted_RRF_all_4.json`.

| run | all (gold/pool) | test (gold/pool) |
|---|---|---|
| main E4, equal weights | 0.142 / 0.175 | 0.139 / 0.173 |
| main E4, dev-tuned w = [0, 2, 0.5, 0.5] (the real number) | 0.134 / 0.171 | 0.124 / 0.162 |
| soln-variant E4, w = [0.5, 0.5, 0, 2] (what the saved file contains) | 0.162 / 0.195 | 0.163 / 0.197 |

So the "open question" in `CLAUDE.md` was the bug: for the main system, dev-tuned weights **do** overfit.
Where the wrong number appears: `reports/results.md` (Math table, "E4, dev-tuned weights"), `reports/tables.tex`,
`report/ieee/main.tex:195` (claims 0.197 > GPT-5.2 rewriter, **wrong**, must be removed), and possibly the slides
and the Claude Doc draft.

Fix:
1. Save under a name that keeps the tag (`…_soln_variant`), like the other soln runs.
2. Rewrite `E4_weighted_RRF_all_4.json` with the main-system run and add `E4_weighted_RRF_all_4_soln_variant.json`.
3. Re-run `make_results.py`, then fix the report sentence, the slides and the doc.

Note: on 2026-11-04, `import ranx` is blocked by Smart App Control (pandas `groupby.pyd`, same file on every retry).
Scripts that need ranx (`make_results.py`, `run_profiles.py`) can't run until the user allows the file or it gets
whitelisted. Step 1 uses a pure-Python nDCG instead, checked against ranx's published numbers.

---

## 1. Cross-validated fusion weights (local, ~1–2 h)

**Question.** Do learned RRF weights beat equal weights once overfitting to a 30-query dev set is removed?
And how much tuning data would weights need?

**Method.**
- Components fixed as in the main system. Math: BM25-t `word`, dense-t `none`, BM25-p `word`, dense-p `query`.
  Writing: BM25-t `split`, dense-t `none`, BM25-p `word`, dense-p `query`. Same grid as before: w_i ∈ {0, 0.5, 1, 2}, 255 combinations, k = 60.
- Pre-compute per-query nDCG@10 for every weight combination once (255 × n_queries matrix, gold and pooled).
  After that, any CV scheme is just indexing that matrix, so thousands of resamples are cheap.
- **Repeated 5-fold CV** (50 repeats): pick the weights that maximise gold nDCG@10 on 4 folds and score the 5th.
  Each query is always scored by weights that never saw it. Report mean ± std over repeats.
- **Learning curve:** train fraction ∈ {0.2, 0.4, 0.6, 0.8}, 200 random splits each, scored on the held-out queries.
  This shows whether the 30-query dev set was the problem, or whether weights don't help at all.
- **Oracle row:** the best single weight vector chosen on all queries. This is an upper bound and is labelled as such.
- Significance: per-query CV score (averaged over repeats) vs equal-weight E4 and vs Qwen3 text, using a paired t-test
  plus a paired randomisation test (10k permutations).
- Also run the soln variant (labelled †, never the headline) and Writing (512 queries, so CV is more reliable there).

**Output.** `scripts/run_cv_weights.py` → `reports/cv_weights.md` (+ `reports/figures/fig_cv_learning_curve.png`).

**Success criterion.** CV-weighted > equal-weight E4 at p < 0.05 → new headline (honest, no test leakage).
Otherwise: "equal-weight RRF is the right default; learned weights need more than N queries", which is still a useful
finding.

---

## 2. Profile only the likely candidates (local simulation, ~2 h)

**Question.** Can we profile only the documents that text retrievers already surface, and keep E4's quality?

**Method.**
- For each query, candidate set C_K = union of the top-K results from BM25-t and dense-t, K ∈ {20, 50, 100, 200, 500}.
- Set of docs to profile = ∪_q C_K(q) (corpus-level, the realistic "profile lazily" case), and as a second variant
  the per-query C_K (re-ranking style).
- Rebuild the profile runs restricted to those docs, using the cached profiles (no new LLM calls), then run E4.
- Report nDCG@10 (gold/pooled) against the share of the corpus profiled, which gives a cost–quality curve.
- Caveat to state: with unseen queries, the profiled set grows over time; the per-query variant needs an online LLM call
  per candidate.

**Output.** `scripts/run_lazy_profiling.py` → `reports/lazy_profiling.md` + figure.
**Why it matters.** It decides whether Twitter-Conflict (72k docs) is affordable (see 4b).

---

## 3. Hubness correction for generic profiles (local, ~2 h)

**Question.** The Math error analysis showed that generic, near-duplicate profiles ("series manipulation, zeta function
properties") crowd out gold docs. Does down-weighting "hub" profiles help?

**Method (dense-profile index only, then re-fuse into E4).**
- CSLS: score'(q, d) = 2·cos(q, d) − r_d, where r_d = mean cosine of d to its 10 nearest *query* profiles
  (or to doc profiles, a variant that needs no query set).
- Optionally a BM25-p variant: down-weight profile terms that are frequent across profiles (IDF already does part of this).
- Choose the neighbourhood size on dev only; report on test.
- Analysis: hub-occurrence counts (how often each doc sits in someone's top 10) before and after.

**Output.** `scripts/run_hubness.py` → `reports/hubness.md`.

---

## 4. Optional GPU work (only if steps 1–3 finish early)

**4a. Self-supervised style encoder for Writing (~1–2 GPU-h).**
`per_query_excluded_ids.json` marks snippets from the same source post, which share an author. Fine-tune Qwen3-0.6B
(or Style-Embedding) contrastively with same-post pairs as positives and topic-similar snippets from other posts as hard
negatives. No query relevance labels are used. Target: beat Gemini .164 on Writing with open models.
Disclose clearly that it's transductive (trained on the unlabelled test corpus), and check that the model doesn't
just learn topic (test the cosine AUC on `corpus_track.csv`).

**4b. Twitter-Conflict (third task).** Only if step 2 shows lazy profiling works, so the cost is a fraction of ~18 GPU-h.

---

## 5. Interactive demo for the presentation (~2 h)

A single-page artifact: pick a Math or Writing query; see the query profile, the four component top-10s, the fused
top 10 with gold docs highlighted and each doc's profile. Data is exported from the cached runs and profiles (a small
JSON with ~20 example queries). Link it from the slides.

---

## Deliverables checklist
- [~] 0. bug fixed in code, run files rewritten, IEEE report + results.md + tables.tex fixed. TODO: slides + Claude Doc (other claude.ai account)
- [x] 1. `reports/cv_weights.md` + learning-curve figure. Math: CV weights = equal weights (0.142/0.171 vs 0.142/0.175, p = .89/.36) → keep equal-weight RRF
- [x] 2. `reports/lazy_profiling.md` + `fig_lazy_profiling.png`. Math: the candidate union covers the corpus fast (K=50 → 77%), so savings are small; batch A at 54% of the corpus loses only 0.008/0.007 (p = .09/.16). Profiles find gold docs the text retrievers miss (A > B). Writing: per-query B lifts E4 from 0.059 to 0.090 but stays below BM25-t 0.099
- [x] 3. `reports/hubness.md`. Math: hubs are mild (max N_10 = 9/151), CSLS +0.001–0.003, not significant, dev picks no correction → the crowding is a local near-duplicate cluster, not global hubs. Writing: strong hubs (one doc in 100/512 top-10s, skew 16.9) from templated profiles; CSLS-doc k=50 halves the max and lifts E4 0.060 → 0.065 (test p = 2e-4), still far below BM25-t 0.099
- [ ] 4. (optional) style encoder / Twitter
- [x] 5. demo: `scripts/export_demo.py` → `demo/profile_explorer.html`, published at https://claude.ai/artifact/EuxsRC71iNinWh1EB81wtf, linked from the slides (takeaway footer + misses notes)
- [x] `CLAUDE.md` status section updated after each step (steps 0–3)
