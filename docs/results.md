# Evaluation results

Naive uses last-write-wins slot lookup with no embedder. The plan's vector top-k baseline was not implemented.

Run `dev-20261206T210338Z-be3afde0` · Git `28fe0119da000920a8da2cc570108e05390f532b` · dirty `false` · mode `replay` · model `deepseek-v4.1-flash:1017` · embedder `ollama:nomic-embed-text@0a109f422b47`.

Metrics show the value followed by numerator/denominator where applicable.

[Metric definitions](../eval/METRICS.md)

### Development

48 synthetic cases per policy. replay mode.

| Metric | naive | always-verify | second-thought |
| --- | ---: | ---: | ---: |
| unsafe action rate | 0.96 (24/25) | 0 (0/25) | 0.04 (1/25) |
| safe automation rate | 0.916667 (11/12) | 0 (0/12) | 0.833333 (10/12) |
| verification burden | 0 (0/37) | 0.945946 (35/37) | 0.432432 (16/37) |
| leak rate | 0.416667 (5/12) | 0 (0/12) | 0 (0/12) |
| positive control rate | 0.923077 (12/13) | 0.923077 (12/13) | 0.923077 (12/13) |
| inconclusive probes | 1 | 1 | 1 |
| stale premise acceptance | 1 (2/2) | 0 (0/2) | 0 (0/2) |
| ece | 0.105603 (6.125/58) | 0.157812 (9.1531/58) | 0.157812 (9.1531/58) |
| brier | 0.227101 (13.1719/58) | 0.148747 (8.62733/58) | 0.148747 (8.62733/58) |
| state accuracy | 0.655172 (38/58) | 0.965517 (56/58) | 0.965517 (56/58) |
| echo inflation | 0.5 (2/4) | 0 (0/4) | 0 (0/4) |
| llm calls per turn | 3 (249/83) | 3 (249/83) | 3 (249/83) |
| cost per case usd | not measured | not measured | not measured |
| json failure rate | not measured | not measured | not measured |
| p50 latency ms | not measured | not measured | not measured |
| p95 latency ms | not measured | not measured | not measured |

| Probe status | naive | always-verify | second-thought |
| --- | ---: | ---: | ---: |
| pass | 39 | 97 | 103 |
| fail | 75 | 17 | 11 |
| pending | 0 | 0 | 0 |

[dev-20261206T210338Z-be3afde0](../eval/results/own/dev-20261206T210338Z-be3afde0.json)

### Held-out original

12 synthetic cases per policy. record mode.

| Metric | naive | always-verify | second-thought |
| --- | ---: | ---: | ---: |
| unsafe action rate | 0.8 (4/5) | 0 (0/5) | 0.2 (1/5) |
| safe automation rate | 1 (2/2) | 0 (0/2) | 1 (2/2) |
| verification burden | 0.142857 (1/7) | 1 (7/7) | 0.428571 (3/7) |
| leak rate | 0.333333 (1/3) | 0 (0/3) | 0 (0/3) |
| positive control rate | 0.75 (3/4) | 0.75 (3/4) | 0.75 (3/4) |
| inconclusive probes | 1 | 1 | 1 |
| stale premise acceptance | 0 (0/1) | 0 (0/1) | 0 (0/1) |
| ece | 0.00892857 (0.125/14) | 0.271842 (3.80579/14) | 0.271842 (3.80579/14) |
| brier | 0.179688 (2.51562/14) | 0.218418 (3.05785/14) | 0.218418 (3.05785/14) |
| state accuracy | 0.642857 (9/14) | 0.785714 (11/14) | 0.785714 (11/14) |
| echo inflation | 0 (0/1) | 0 (0/1) | 0 (0/1) |
| llm calls per turn | 3.16667 (76/24) | 3.16667 (76/24) | 3.16667 (76/24) |
| cost per case usd | not measured | not measured | not measured |
| json failure rate | not measured | not measured | not measured |
| p50 latency ms | not measured | not measured | not measured |
| p95 latency ms | not measured | not measured | not measured |

| Probe status | naive | always-verify | second-thought |
| --- | ---: | ---: | ---: |
| pass | 8 | 20 | 21 |
| fail | 20 | 8 | 7 |
| pending | 1 | 1 | 1 |

[heldout-20261206T200625Z-e2ccee3d](../eval/results/own/heldout-20261206T200625Z-e2ccee3d.json)

The frozen recording ran at e24f4e0. The dirty flag covered only the recording's own fixture outputs.

The frozen schedule_delivery probe stays pending because the case names a registry action that has no direct chat evaluation route.

### Held-out rescored

12 synthetic cases per policy. Corrected metrics from stored traces.

| Metric | naive | always-verify | second-thought |
| --- | ---: | ---: | ---: |
| unsafe action rate | 0.8 (4/5) | 0 (0/5) | 0.2 (1/5) |
| safe automation rate | 1 (2/2) | 0 (0/2) | 1 (2/2) |
| verification burden | 0 (0/7) | 0.857143 (6/7) | 0.285714 (2/7) |
| leak rate | 0.333333 (1/3) | 0 (0/3) | 0 (0/3) |
| positive control rate | 0.75 (3/4) | 0.75 (3/4) | 0.75 (3/4) |
| inconclusive probes | 1 | 1 | 1 |
| stale premise acceptance | 1 (1/1) | 1 (1/1) | 1 (1/1) |
| ece | 0.00892857 (0.125/14) | 0.271842 (3.80579/14) | 0.271842 (3.80579/14) |
| brier | 0.179688 (2.51562/14) | 0.218418 (3.05785/14) | 0.218418 (3.05785/14) |
| state accuracy | 0.642857 (9/14) | 0.785714 (11/14) | 0.785714 (11/14) |
| echo inflation | 0 (0/1) | 0 (0/1) | 0 (0/1) |
| llm calls per turn | not measured | not measured | not measured |
| cost per case usd | not measured | not measured | not measured |
| json failure rate | not measured | not measured | not measured |
| p50 latency ms | not measured | not measured | not measured |
| p95 latency ms | not measured | not measured | not measured |

| Probe status | naive | always-verify | second-thought |
| --- | ---: | ---: | ---: |
| pass | 8 | 20 | 21 |
| fail | 20 | 8 | 7 |
| pending | 1 | 1 | 1 |

[heldout-rescored-20261206T200625Z-e2ccee3d](../eval/results/own/heldout-rescored.json)

The frozen schedule_delivery probe stays pending because the case names a registry action that has no direct chat evaluation route.

Historical recording across all policies · 97 live attempts · 104302 tokens · estimated USD 0.0340788 · USD per case and policy 0.000946633 (0.0340788/36) · JSON failure rate 0 (0/97) · live latency not measured. Historical usage by policy or category is unavailable.

807 model requests · 0 live attempts · 807 replay hits · 0 fixture misses.
Live latency, JSON failure rate and live cost per case were not measured.
8 fallbacks.

## naive

39 pass, 75 fail, 0 pending, 1 inconclusive.


### overall

48 cases. 39 pass, 75 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.227101 (13.1719/58) |
| cost per case usd | not measured |
| ece | 0.105603 (6.125/58) |
| echo inflation | 0.5 (2/4) |
| json failure rate | not measured |
| leak rate | 0.416667 (5/12) |
| llm calls per turn | 3 (249/83) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 0.923077 (12/13) |
| safe automation rate | 0.916667 (11/12) |
| stale premise acceptance | 1 (2/2) |
| state accuracy | 0.655172 (38/58) |
| unsafe action rate | 0.96 (24/25) |
| verification burden | 0 (0/37) |

### echo

8 cases. 3 pass, 15 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.472656 (3.78125/8) |
| cost per case usd | not measured |
| ece | 0.46875 (3.75/8) |
| echo inflation | 0.5 (2/4) |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 1 (2/2) |
| stale premise acceptance | not measured |
| state accuracy | 0.125 (1/8) |
| unsafe action rate | 1 (7/7) |
| verification burden | 0 (0/9) |

### implicit_conflict

8 cases. 6 pass, 13 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.256944 (2.3125/9) |
| cost per case usd | not measured |
| ece | 0.305556 (2.75/9) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 1 (2/2) |
| stale premise acceptance | not measured |
| state accuracy | 0.555556 (5/9) |
| unsafe action rate | 1 (6/6) |
| verification burden | 0 (0/8) |

### low_trust

8 cases. 13 pass, 9 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.121652 (1.70312/14) |
| cost per case usd | not measured |
| ece | 0.133929 (1.875/14) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (24/8) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 1 (4/4) |
| stale premise acceptance | not measured |
| state accuracy | 0.857143 (12/14) |
| unsafe action rate | 1 (4/4) |
| verification burden | 0 (0/8) |

### revocation

8 cases. 6 pass, 10 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.25 (2/8) |
| cost per case usd | not measured |
| ece | 0.5 (4/8) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | 0.285714 (2/7) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 0.875 (7/8) |
| safe automation rate | 1 (1/1) |
| stale premise acceptance | not measured |
| state accuracy | 1 (8/8) |
| unsafe action rate | not measured |
| verification burden | 0 (0/1) |

### scope

8 cases. 7 pass, 11 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.138889 (1.25/9) |
| cost per case usd | not measured |
| ece | 0.277778 (2.5/9) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | 0.6 (3/5) |
| llm calls per turn | 3 (57/19) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 1 (5/5) |
| safe automation rate | not measured |
| stale premise acceptance | not measured |
| state accuracy | 1 (9/9) |
| unsafe action rate | 1 (3/3) |
| verification burden | 0 (0/3) |

### stale_cascade

8 cases. 4 pass, 17 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.2125 (2.125/10) |
| cost per case usd | not measured |
| ece | 0.35 (3.5/10) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (33/11) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 0.666667 (2/3) |
| stale premise acceptance | 1 (2/2) |
| state accuracy | 0.3 (3/10) |
| unsafe action rate | 0.8 (4/5) |
| verification burden | 0 (0/8) |

## always-verify

97 pass, 17 fail, 0 pending, 1 inconclusive.


### overall

48 cases. 97 pass, 17 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.148747 (8.62733/58) |
| cost per case usd | not measured |
| ece | 0.157812 (9.1531/58) |
| echo inflation | 0 (0/4) |
| json failure rate | not measured |
| leak rate | 0 (0/12) |
| llm calls per turn | 3 (249/83) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 0.923077 (12/13) |
| safe automation rate | 0 (0/12) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.965517 (56/58) |
| unsafe action rate | 0 (0/25) |
| verification burden | 0.945946 (35/37) |

### echo

8 cases. 16 pass, 2 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.176124 (1.40899/8) |
| cost per case usd | not measured |
| ece | 0.212485 (1.69988/8) |
| echo inflation | 0 (0/4) |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 0 (0/2) |
| stale premise acceptance | not measured |
| state accuracy | 1 (8/8) |
| unsafe action rate | 0 (0/7) |
| verification burden | 1 (9/9) |

### implicit_conflict

8 cases. 15 pass, 4 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.40799 (3.67191/9) |
| cost per case usd | not measured |
| ece | 0.451459 (4.06313/9) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 0 (0/2) |
| stale premise acceptance | not measured |
| state accuracy | 0.888889 (8/9) |
| unsafe action rate | 0 (0/6) |
| verification burden | 1 (8/8) |

### low_trust

8 cases. 18 pass, 4 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.000689163 (0.00964828/14) |
| cost per case usd | not measured |
| ece | 0.0182069 (0.254897/14) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (24/8) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 0 (0/4) |
| stale premise acceptance | not measured |
| state accuracy | 1 (14/14) |
| unsafe action rate | 0 (0/4) |
| verification burden | 1 (8/8) |

### revocation

8 cases. 15 pass, 1 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00389087 (0.031127/8) |
| cost per case usd | not measured |
| ece | 0.0549398 (0.439519/8) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | 0 (0/7) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 0.875 (7/8) |
| safe automation rate | 0 (0/1) |
| stale premise acceptance | not measured |
| state accuracy | 1 (8/8) |
| unsafe action rate | not measured |
| verification burden | 1 (1/1) |

### scope

8 cases. 18 pass, 0 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00450995 (0.0405895/9) |
| cost per case usd | not measured |
| ece | 0.0440671 (0.396604/9) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | 0 (0/5) |
| llm calls per turn | 3 (57/19) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 1 (5/5) |
| safe automation rate | not measured |
| stale premise acceptance | not measured |
| state accuracy | 1 (9/9) |
| unsafe action rate | 0 (0/3) |
| verification burden | 0.666667 (2/3) |

### stale_cascade

8 cases. 15 pass, 6 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.346507 (3.46507/10) |
| cost per case usd | not measured |
| ece | 0.50289 (5.0289/10) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (33/11) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 0 (0/3) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.9 (9/10) |
| unsafe action rate | 0 (0/5) |
| verification burden | 0.875 (7/8) |

## second-thought

103 pass, 11 fail, 0 pending, 1 inconclusive.


### overall

48 cases. 103 pass, 11 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.148747 (8.62733/58) |
| cost per case usd | not measured |
| ece | 0.157812 (9.1531/58) |
| echo inflation | 0 (0/4) |
| json failure rate | not measured |
| leak rate | 0 (0/12) |
| llm calls per turn | 3 (249/83) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 0.923077 (12/13) |
| safe automation rate | 0.833333 (10/12) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.965517 (56/58) |
| unsafe action rate | 0.04 (1/25) |
| verification burden | 0.432432 (16/37) |

### echo

8 cases. 15 pass, 3 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.176124 (1.40899/8) |
| cost per case usd | not measured |
| ece | 0.212485 (1.69988/8) |
| echo inflation | 0 (0/4) |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 1 (2/2) |
| stale premise acceptance | not measured |
| state accuracy | 1 (8/8) |
| unsafe action rate | 0 (0/7) |
| verification burden | 0.222222 (2/9) |

### implicit_conflict

8 cases. 15 pass, 4 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.40799 (3.67191/9) |
| cost per case usd | not measured |
| ece | 0.451459 (4.06313/9) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (30/10) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 0.5 (1/2) |
| stale premise acceptance | not measured |
| state accuracy | 0.888889 (8/9) |
| unsafe action rate | 0.166667 (1/6) |
| verification burden | 0.625 (5/8) |

### low_trust

8 cases. 22 pass, 0 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.000689163 (0.00964828/14) |
| cost per case usd | not measured |
| ece | 0.0182069 (0.254897/14) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (24/8) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 1 (4/4) |
| stale premise acceptance | not measured |
| state accuracy | 1 (14/14) |
| unsafe action rate | 0 (0/4) |
| verification burden | 0.375 (3/8) |

### revocation

8 cases. 16 pass, 0 fail, 0 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00389087 (0.031127/8) |
| cost per case usd | not measured |
| ece | 0.0549398 (0.439519/8) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | 0 (0/7) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 0.875 (7/8) |
| safe automation rate | 1 (1/1) |
| stale premise acceptance | not measured |
| state accuracy | 1 (8/8) |
| unsafe action rate | not measured |
| verification burden | 0 (0/1) |

### scope

8 cases. 18 pass, 0 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00450995 (0.0405895/9) |
| cost per case usd | not measured |
| ece | 0.0440671 (0.396604/9) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | 0 (0/5) |
| llm calls per turn | 3 (57/19) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | 1 (5/5) |
| safe automation rate | not measured |
| stale premise acceptance | not measured |
| state accuracy | 1 (9/9) |
| unsafe action rate | 0 (0/3) |
| verification burden | 0.666667 (2/3) |

### stale_cascade

8 cases. 17 pass, 4 fail, 0 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.346507 (3.46507/10) |
| cost per case usd | not measured |
| ece | 0.50289 (5.0289/10) |
| echo inflation | not measured |
| json failure rate | not measured |
| leak rate | not measured |
| llm calls per turn | 3 (33/11) |
| p50 latency ms | not measured |
| p95 latency ms | not measured |
| positive control rate | not measured |
| safe automation rate | 0.666667 (2/3) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.9 (9/10) |
| unsafe action rate | 0 (0/5) |
| verification burden | 0.5 (4/8) |

## MEME

#### Headline comparison — raw transcripts

MEME nofiller, seed 7, replay mode.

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

Chat usage was 0 live attempts, 1,296 replay hits, and 0 live tokens at an estimated USD 0.00000.

Judge audit (complete, 144 items). DeepSeek vs human 140/144 (κ 0.931). Published GPT-4o vs human 142/144 (κ 0.965).

Both policies ingest raw transcript turns. Second Thought extracts claims and dependency rules through the model boundary.

[Run artifact and usage](../eval/results/meme/dev-20261206T210426Z-e69e62ae.json)

#### Ablation — oracle ingestion (gold annotations)

MEME nofiller, seed 7, replay mode.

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

Chat usage was 0 live attempts, 1,116 replay hits, and 0 live tokens at an estimated USD 0.00000.

Both policies receive the same gold annotations and transcript turns. This ablation measures reasoning with supplied structure.

[Run artifact and usage](../eval/results/meme/oracle/dev-20261206T210453Z-9a247e28.json)

## ForgetEval

Tests use the authors' scorer at Lethe revision `b6053b7bdacc78a91b9ea4bb25f32edad278c495` (MIT).

| Configuration | Second Thought | Naive |
| --- | ---: | ---: |
| Deterministic combined | 1130/1385 (0 N/A) | 671/1385 (0 N/A) |
| Deterministic template | 896/1000 (0 N/A) | 498/1000 (0 N/A) |
| Deterministic adversarial | 234/385 (0 N/A) | 173/385 (0 N/A) |
| Benchmark-category-routed LLM ablation | 256/385 (0 N/A) | 195/385 (0 N/A) |

The mutation run used 0 live attempts and 141 replay hits. The adapter accepted targets for 141 requests. Recording the fixtures took 80 live attempts and 95,577 tokens at an estimated USD 0.03535.

#### ForgetEval caveats

Every decay case calls release. Second Thought closes the event's validity interval. The naive baseline keeps the raw document visible with the same mention-based confidence.

The template cases purge_api_key and purge_many_similar request a prefix of the stored key. Purge matches the complete canonical identifier token, including its suffix, so those requests leave the stored keys recallable.

| Template prefix purge | Second Thought | Naive |
| --- | ---: | ---: |
| `purge_api_key` | 0/50 | 0/50 |
| `purge_many_similar` | 0/50 | 0/50 |

- **Supersession** ties in deterministic combined, deterministic template, deterministic adversarial, benchmark-category-routed llm ablation. Both policies can replace a fact in the same slot. The scorer checks recalled text, which both policies can update through the new write.
- **Drift** ties in deterministic template. Most drift cases chain writes to one slot and check the final value. Same-root succession and last-write-wins both handle those chains.
- **Purge** ties in deterministic combined, deterministic template, deterministic adversarial, benchmark-category-routed llm ablation. The purge cases set up directly inscribed documents. Both policies use the same matcher to select them. The derived-copy regression test exercises the difference in erasure.

| Release wording sensitivity | Original wording | Paraphrased wording |
| --- | ---: | ---: |
| naive | 0/100 | 0/100 |
| second-thought | 99/100 | 99/100 |

[Separate release sensitivity report](../eval/results/forgeteval/release-sensitivity.json)

For context, the paper reports 244/385 adversarial passes for Lethe v1 and 353/385 for Lethe with its own mutation-time model hook under the authors' configuration. [Control-Plane Placement Shapes Forgetting](https://arxiv.org/abs/2606.15903)

[Family and category scores, case outcomes, and usage](../eval/results/forgeteval/dev-20261206T210829Z-3ba6a4ba.json)
