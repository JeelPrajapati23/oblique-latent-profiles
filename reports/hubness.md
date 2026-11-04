# Extension 3: hubness reduction on the dense-profile index

See the docstring of `scripts/run_hubness.py` for the configurations. All runs masked; nDCG in numpy (`obliq.npeval`); config `none` is asserted to reproduce the saved main E4 run. `csls_query` uses the (unlabelled) query set, so it is transductive.

## math

Cells are gold/pool nDCG@10. dense-p = the dense-profile index alone (E3), E4 = RRF of all four. p = paired t-test on the 121 test queries, +/− = better/worse on average. Hub columns use dense-p's top 10: skewness of N_10, the largest N_10, share of docs in no query's top 10.

Text baseline `qwen3-0.6b_text_none`: 0.117/0.147 (test 0.113/0.144).

| config | dense-p | E4 | E4 dev | E4 test | p E4 vs main E4 | p E4 vs baseline | N_10 skew | max N_10 | never in top 10 |
|---|---|---|---|---|---|---|---|---|---|
| none ← picked on dev | 0.120/0.134 | 0.142/0.175 | 0.152/0.183 | 0.139/0.173 | – | 0.023+/0.013+ | 3.7 | 9 | 74% |
| center | 0.126/0.140 | 0.140/0.173 | 0.145/0.177 | 0.139/0.173 | 0.92+/0.97− | 0.025+/0.015+ | 4.2 | 12 | 74% |
| csls_doc k=5 | 0.117/0.136 | 0.143/0.176 | 0.150/0.180 | 0.141/0.175 | 0.44+/0.46+ | 0.021+/0.011+ | 3.4 | 11 | 72% |
| csls_query k=5 | 0.092/0.111 | 0.130/0.163 | 0.140/0.173 | 0.127/0.160 | 0.00057−/0.00098− | 0.23+/0.15+ | 2.5 | 7 | 70% |
| csls_doc k=10 | 0.121/0.141 | 0.143/0.176 | 0.150/0.180 | 0.141/0.175 | 0.46+/0.43+ | 0.02+/0.0097+ | 3.3 | 10 | 72% |
| csls_query k=10 | 0.102/0.119 | 0.133/0.168 | 0.138/0.171 | 0.132/0.167 | 0.0075−/0.043− | 0.11+/0.05+ | 2.5 | 7 | 70% |
| csls_doc k=20 | 0.120/0.139 | 0.143/0.176 | 0.147/0.179 | 0.142/0.176 | 0.22+/0.33+ | 0.016+/0.009+ | 3.3 | 10 | 72% |
| csls_query k=20 | 0.105/0.122 | 0.136/0.170 | 0.138/0.170 | 0.136/0.171 | 0.19−/0.41− | 0.05+/0.023+ | 2.7 | 7 | 71% |
| csls_doc k=50 | 0.123/0.141 | 0.145/0.177 | 0.151/0.183 | 0.143/0.176 | 0.17+/0.31+ | 0.015+/0.0088+ | 3.4 | 10 | 73% |
| csls_query k=50 | 0.115/0.131 | 0.139/0.173 | 0.140/0.172 | 0.138/0.173 | 0.69−/1− | 0.036+/0.015+ | 3.1 | 7 | 72% |

Picked on dev: **none**. On test vs main E4 (pool): 0 queries better, 0 worse, 121 tied.

## writing

Cells are gold nDCG@10. dense-p = the dense-profile index alone (E3), E4 = RRF of all four. p = paired t-test on the 410 test queries, +/− = better/worse on average. Hub columns use dense-p's top 10: skewness of N_10, the largest N_10, share of docs in no query's top 10.

Text baseline `bm25_text_split`: 0.099 (test 0.095).

| config | dense-p | E4 | E4 dev | E4 test | p E4 vs main E4 | p E4 vs baseline | N_10 skew | max N_10 | never in top 10 |
|---|---|---|---|---|---|---|---|---|---|
| none | 0.009 | 0.060 | 0.073 | 0.056 | – | 5.1e-09− | 16.9 | 100 | 85% |
| center | 0.013 | 0.065 | 0.073 | 0.063 | 0.0011+ | 9.3e-07− | 14.5 | 88 | 85% |
| csls_doc k=5 | 0.014 | 0.065 | 0.073 | 0.064 | 6.1e-05+ | 1.1e-06− | 9.8 | 49 | 82% |
| csls_query k=5 | 0.003 | 0.054 | 0.067 | 0.050 | 0.0016− | 4.4e-13− | 4.5 | 16 | 74% |
| csls_doc k=10 | 0.014 | 0.065 | 0.072 | 0.063 | 0.00032+ | 9.3e-07− | 9.4 | 48 | 82% |
| csls_query k=10 | 0.005 | 0.055 | 0.068 | 0.052 | 0.0076− | 2.6e-12− | 4.3 | 14 | 74% |
| csls_doc k=20 | 0.014 | 0.065 | 0.072 | 0.063 | 0.0002+ | 1.2e-06− | 9.4 | 49 | 82% |
| csls_query k=20 | 0.006 | 0.057 | 0.070 | 0.053 | 0.056− | 2.4e-11− | 4.5 | 16 | 74% |
| csls_doc k=50 ← picked on dev | 0.014 | 0.065 | 0.073 | 0.063 | 0.00019+ | 1.1e-06− | 9.1 | 44 | 82% |
| csls_query k=50 | 0.008 | 0.058 | 0.070 | 0.055 | 0.32− | 1.1e-10− | 4.8 | 19 | 74% |

Picked on dev: **csls_doc k=50**. On test vs main E4 (gold): 65 queries better, 44 worse, 301 tied.
