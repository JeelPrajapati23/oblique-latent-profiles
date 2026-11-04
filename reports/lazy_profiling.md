# Extension 2: profile only the likely candidates

Simulated from cached profiles and embeddings (no new LLM calls); see the docstring of `scripts/run_lazy_profiling.py` for variants A (batch), B (per-query re-ranking, deployable) and R (random subset of the same size). All runs masked; nDCG in numpy (`obliq.npeval`), and the script asserts the full-corpus case reproduces the saved E4 run.

## math

151 queries, 3508 docs. Cells are gold/pool nDCG@10 over all queries unless marked test; p = paired t-test on the 121 test queries (dev/test split from `splits/math.json`), +/− = better/worse on average. Gold recall of C_K = share of each query's gold docs inside its candidate set. GPU-min = measured full-corpus cost (16 GPU-min) × share profiled.

Reference points: full E4 (100% profiled) 0.142/0.175 (test 0.139/0.173); `qwen3-0.6b_text_none` 0.117/0.147; text-only RRF (0% profiled) 0.098/0.124.

| K | docs profiled | GPU-min | mean C_K(q) | gold recall of C_K | A batch | B per-query | R random | B (test) | p A vs full | p B vs full | p B vs base |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 1304 (37%) | 5.9 | 19 | 0.09 | 0.129/0.160 | 0.106/0.135 | 0.099/0.119 | 0.109/0.136 | 0.016−/0.016− | 0.00035−/5.7e-05− | 0.57−/0.42− |
| 20 | 1884 (54%) | 8.6 | 37 | 0.16 | 0.134/0.168 | 0.112/0.144 | 0.103/0.126 | 0.113/0.143 | 0.093−/0.16− | 0.001−/0.0002− | 0.99+/0.94− |
| 50 | 2713 (77%) | 12.4 | 91 | 0.27 | 0.139/0.172 | 0.132/0.163 | 0.108/0.136 | 0.130/0.161 | 0.2−/0.32− | 0.088−/0.038− | 0.12+/0.13+ |
| 100 | 3202 (91%) | 14.6 | 180 | 0.36 | 0.141/0.174 | 0.136/0.169 | 0.133/0.164 | 0.133/0.167 | 0.15−/0.15− | 0.18−/0.22− | 0.076+/0.043+ |
| 200 | 3438 (98%) | 15.7 | 355 | 0.49 | 0.142/0.175 | 0.139/0.173 | 0.136/0.170 | 0.135/0.170 | identical/identical | 0.26−/0.41− | 0.045+/0.022+ |
| 500 | 3504 (100%) | 16.0 | 854 | 0.69 | 0.142/0.175 | 0.141/0.174 | 0.141/0.174 | 0.138/0.172 | identical/identical | 0.69−/0.65− | 0.027+/0.015+ |

## writing

512 queries, 10389 docs. Cells are gold nDCG@10 over all queries unless marked test; p = paired t-test on the 410 test queries (dev/test split from `splits/writing.json`), +/− = better/worse on average. Gold recall of C_K = share of each query's gold docs inside its candidate set. GPU-min = measured full-corpus cost (158 GPU-min) × share profiled.

Reference points: full E4 (100% profiled) 0.060 (test 0.056); `bm25_text_split` 0.099; text-only RRF (0% profiled) 0.085.

| K | docs profiled | GPU-min | mean C_K(q) | gold recall of C_K | A batch | B per-query | R random | B (test) | p A vs full | p B vs full | p B vs base |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 3497 (34%) | 53.2 | 19 | 0.10 | 0.064 | 0.090 | 0.049 | 0.084 | 0.0065+ | 1.7e-09+ | 0.024− |
| 20 | 5196 (50%) | 79.0 | 38 | 0.14 | 0.062 | 0.088 | 0.053 | 0.082 | 0.016+ | 2.7e-10+ | 0.028− |
| 50 | 7675 (74%) | 116.7 | 94 | 0.21 | 0.060 | 0.086 | 0.054 | 0.081 | 0.45+ | 5.2e-13+ | 0.029− |
| 100 | 9130 (88%) | 138.9 | 188 | 0.29 | 0.059 | 0.082 | 0.056 | 0.080 | 0.27− | 3.8e-13+ | 0.018− |
| 200 | 9991 (96%) | 151.9 | 374 | 0.38 | 0.059 | 0.077 | 0.058 | 0.075 | 0.56− | 9.7e-11+ | 0.0028− |
| 500 | 10348 (100%) | 157.4 | 922 | 0.54 | 0.059 | 0.071 | 0.059 | 0.068 | 0.24− | 1.8e-07+ | 9.4e-05− |
