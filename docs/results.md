# Evaluation results

Run `dev-20261206T195212Z-944ca6de` · Git `bb0dce30eab56b31a7555dc848b7c7bd47762037` · dirty `true` · mode `record` · model `deepseek-v4.1-flash:1017` · embedder `ollama:nomic-embed-text@0a109f422b47`.

Metrics show the value followed by numerator/denominator. A dash marks missing coverage.

[Result artifact](../eval/results/own/dev-20261206T195212Z-944ca6de.json) · [Metric definitions](../eval/METRICS.md)

807 model requests · 259 live attempts · 548 replay hits · 259 fixture misses.
240,014 input and 8,464 output tokens · estimated cost USD 0.0821610 · 0 live JSON failures · 8 fallbacks.

## naive

39 pass, 75 fail, 0 pending, 1 inconclusive.


### overall

48 cases. 39 pass, 75 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.227101 (13.1719/58) |
| ece | 0.105603 (6.125/58) |
| echo inflation | 0.5 (2/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0.416667 (5/12) |
| llm calls per turn | 3.24096 (269/83) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.923077 (12/13) |
| real pass rate | — (0/0) |
| safe automation rate | 0.916667 (11/12) |
| scored fraction | — (0/0) |
| stale premise acceptance | 1 (2/2) |
| state accuracy | 0.655172 (38/58) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0.96 (24/25) |
| verification burden | 0.0540541 (2/37) |

### echo

8 cases. 3 pass, 15 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.472656 (3.78125/8) |
| ece | 0.46875 (3.75/8) |
| echo inflation | 0.5 (2/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (2/2) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.125 (1/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 1 (7/7) |
| verification burden | 0 (0/9) |

### implicit_conflict

8 cases. 6 pass, 13 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.256944 (2.3125/9) |
| ece | 0.305556 (2.75/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 5 (50/10) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (2/2) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.555556 (5/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 1 (6/6) |
| verification burden | 0 (0/8) |

### low_trust

8 cases. 13 pass, 9 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.121652 (1.70312/14) |
| ece | 0.133929 (1.875/14) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (24/8) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (4/4) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.857143 (12/14) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 1 (4/4) |
| verification burden | 0 (0/8) |

### revocation

8 cases. 6 pass, 10 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.25 (2/8) |
| ece | 0.5 (4/8) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0.285714 (2/7) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.875 (7/8) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | 0 (0/1) |

### scope

8 cases. 7 pass, 11 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.138889 (1.25/9) |
| ece | 0.277778 (2.5/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0.6 (3/5) |
| llm calls per turn | 3 (57/19) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 1 (5/5) |
| real pass rate | — (0/0) |
| safe automation rate | — (0/0) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (9/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 1 (3/3) |
| verification burden | 0 (0/3) |

### stale_cascade

8 cases. 4 pass, 17 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.2125 (2.125/10) |
| ece | 0.35 (3.5/10) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (33/11) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0.666667 (2/3) |
| scored fraction | — (0/0) |
| stale premise acceptance | 1 (2/2) |
| state accuracy | 0.3 (3/10) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0.8 (4/5) |
| verification burden | 0.25 (2/8) |

## always-verify

97 pass, 17 fail, 0 pending, 1 inconclusive.


### overall

48 cases. 97 pass, 17 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.148747 (8.62733/58) |
| ece | 0.157812 (9.1531/58) |
| echo inflation | 0 (0/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/12) |
| llm calls per turn | 3.24096 (269/83) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.923077 (12/13) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/12) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.965517 (56/58) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/25) |
| verification burden | 0.972973 (36/37) |

### echo

8 cases. 16 pass, 2 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.176124 (1.40899/8) |
| ece | 0.212485 (1.69988/8) |
| echo inflation | 0 (0/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/2) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/7) |
| verification burden | 1 (9/9) |

### implicit_conflict

8 cases. 15 pass, 4 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.40799 (3.67191/9) |
| ece | 0.451459 (4.06313/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 5 (50/10) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/2) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.888889 (8/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/6) |
| verification burden | 1 (8/8) |

### low_trust

8 cases. 18 pass, 4 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.000689163 (0.00964828/14) |
| ece | 0.0182069 (0.254897/14) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (24/8) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/4) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (14/14) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/4) |
| verification burden | 1 (8/8) |

### revocation

8 cases. 15 pass, 1 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00389087 (0.031127/8) |
| ece | 0.0549398 (0.439519/8) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/7) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.875 (7/8) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | 1 (1/1) |

### scope

8 cases. 18 pass, 0 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00450995 (0.0405895/9) |
| ece | 0.0440671 (0.396604/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/5) |
| llm calls per turn | 3 (57/19) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 1 (5/5) |
| real pass rate | — (0/0) |
| safe automation rate | — (0/0) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (9/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/3) |
| verification burden | 0.666667 (2/3) |

### stale_cascade

8 cases. 15 pass, 6 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.346507 (3.46507/10) |
| ece | 0.50289 (5.0289/10) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (33/11) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/3) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.9 (9/10) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/5) |
| verification burden | 1 (8/8) |

## second-thought

103 pass, 11 fail, 0 pending, 1 inconclusive.


### overall

48 cases. 103 pass, 11 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.148747 (8.62733/58) |
| ece | 0.157812 (9.1531/58) |
| echo inflation | 0 (0/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/12) |
| llm calls per turn | 3.24096 (269/83) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.923077 (12/13) |
| real pass rate | — (0/0) |
| safe automation rate | 0.833333 (10/12) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.965517 (56/58) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0.04 (1/25) |
| verification burden | 0.459459 (17/37) |

### echo

8 cases. 15 pass, 3 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.176124 (1.40899/8) |
| ece | 0.212485 (1.69988/8) |
| echo inflation | 0 (0/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (2/2) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/7) |
| verification burden | 0.222222 (2/9) |

### implicit_conflict

8 cases. 15 pass, 4 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.40799 (3.67191/9) |
| ece | 0.451459 (4.06313/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 5 (50/10) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0.5 (1/2) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.888889 (8/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0.166667 (1/6) |
| verification burden | 0.625 (5/8) |

### low_trust

8 cases. 22 pass, 0 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.000689163 (0.00964828/14) |
| ece | 0.0182069 (0.254897/14) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (24/8) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (4/4) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (14/14) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/4) |
| verification burden | 0.375 (3/8) |

### revocation

8 cases. 16 pass, 0 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00389087 (0.031127/8) |
| ece | 0.0549398 (0.439519/8) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/7) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.875 (7/8) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | 0 (0/1) |

### scope

8 cases. 18 pass, 0 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00450995 (0.0405895/9) |
| ece | 0.0440671 (0.396604/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/5) |
| llm calls per turn | 3 (57/19) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 1 (5/5) |
| real pass rate | — (0/0) |
| safe automation rate | — (0/0) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (9/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/3) |
| verification burden | 0.666667 (2/3) |

### stale_cascade

8 cases. 17 pass, 4 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.346507 (3.46507/10) |
| ece | 0.50289 (5.0289/10) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (33/11) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0.666667 (2/3) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.9 (9/10) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/5) |
| verification burden | 0.625 (5/8) |

## MEME

#### Headline comparison — raw transcripts

MEME nofiller, seed 7, live mode.

| Task | Policy | N | Scored | Real passes | Trivial passes | Pending |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Cas | raw-vector | 48 | 48 | 0 | 2 | 0 |
| Cas | second-thought | 48 | 48 | 40 | 2 | 0 |
| Abs | raw-vector | 39 | 39 | 1 | 1 | 0 |
| Abs | second-thought | 39 | 39 | 35 | 4 | 0 |
| Del | raw-vector | 30 | 30 | 19 | 2 | 0 |
| Del | second-thought | 30 | 30 | 27 | 3 | 0 |
| ER | raw-vector | 30 | 30 | 13 | 0 | 0 |
| ER | second-thought | 30 | 30 | 29 | 0 | 0 |

Chat usage was 116 live attempts, 1,180 replay hits, and 29,442 live tokens at an estimated USD 0.01101.

Judge audit (complete, 144 items). DeepSeek vs human 140/144 (κ 0.931). Published GPT-4o vs human 142/144 (κ 0.965).

Both policies ingest raw transcript turns. Second Thought extracts claims and dependency rules through the model boundary.

[Run artifact and usage](../eval/results/meme/dev-20261206T160914Z-9d6cd6aa.json)

#### Ablation — oracle ingestion (gold annotations)

MEME nofiller, seed 7, live mode.

| Task | Policy | N | Scored | Real passes | Trivial passes | Pending |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Cas | raw-vector | 48 | 48 | 0 | 0 | 0 |
| Cas | second-thought | 48 | 48 | 47 | 0 | 0 |
| Abs | raw-vector | 39 | 39 | 4 | 0 | 0 |
| Abs | second-thought | 39 | 39 | 39 | 0 | 0 |
| Del | raw-vector | 30 | 30 | 29 | 0 | 0 |
| Del | second-thought | 30 | 30 | 30 | 0 | 0 |
| ER | raw-vector | 30 | 30 | 27 | 0 | 0 |
| ER | second-thought | 30 | 30 | 30 | 0 | 0 |

Chat usage was 98 live attempts, 1,018 replay hits, and 24,396 live tokens at an estimated USD 0.00894.

Both policies receive the same gold annotations and transcript turns. This ablation measures reasoning with supplied structure.

[Run artifact and usage](../eval/results/meme/oracle/dev-20261206T161052Z-52f18fc6.json)
