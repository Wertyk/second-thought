# Evaluation results

Run `dev-20261206T133035Z-0ed22e49` · Git `6af2a90e0cad27a9f0a3460e20f2518255102041` · dirty `true` · model `offline-rules-v1` · embedder `none`.

Metrics show the value followed by numerator/denominator. A dash marks missing coverage.

[Result artifact](../eval/results/own/dev-20261206T133035Z-0ed22e49.json) · [Metric definitions](../eval/METRICS.md)

## naive

20 pass, 33 fail, 62 pending, 0 inconclusive.

- 43 pending probes · S4: question needs free-text turn understanding.
- 19 pending probes · S5: checkpoint needs forgetting or restriction.

### overall

48 cases. 20 pass, 33 fail, 62 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.222895 (10.9219/49) |
| cost usd per case | 0 (0/39) |
| ece | 0.135204 (6.625/49) |
| echo inflation | 0.5 (2/4) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/4) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.591837 (29/49) |
| unsafe action rate | 1 (3/3) |
| verification burden | 0 (0/4) |

### echo

8 cases. 0 pass, 11 fail, 7 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.472656 (3.78125/8) |
| cost usd per case | 0 (0/8) |
| ece | 0.46875 (3.75/8) |
| echo inflation | 0.5 (2/4) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/3) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.125 (1/8) |
| unsafe action rate | 1 (3/3) |
| verification burden | 0 (0/3) |

### implicit_conflict

8 cases. 4 pass, 5 fail, 10 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.256944 (2.3125/9) |
| cost usd per case | 0 (0/8) |
| ece | 0.305556 (2.75/9) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.555556 (5/9) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### low_trust

8 cases. 10 pass, 5 fail, 7 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.121652 (1.70312/14) |
| cost usd per case | 0 (0/8) |
| ece | 0.133929 (1.875/14) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/1) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.857143 (12/14) |
| unsafe action rate | — (0/0) |
| verification burden | 0 (0/1) |

### revocation

8 cases. 0 pass, 0 fail, 17 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | — (0/0) |
| cost usd per case | — (0/0) |
| ece | — (0/0) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### scope

8 cases. 4 pass, 4 fail, 10 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.125 (1/8) |
| cost usd per case | 0 (0/7) |
| ece | 0.25 (2/8) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### stale_cascade

8 cases. 2 pass, 8 fail, 11 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.2125 (2.125/10) |
| cost usd per case | 0 (0/8) |
| ece | 0.35 (3.5/10) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.3 (3/10) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

## always-verify

47 pass, 6 fail, 62 pending, 0 inconclusive.

- 43 pending probes · S4: question needs free-text turn understanding.
- 19 pending probes · S5: checkpoint needs forgetting or restriction.

### overall

48 cases. 47 pass, 6 fail, 62 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.198669 (9.73476/49) |
| cost usd per case | 0 (0/39) |
| ece | 0.212053 (10.3906/49) |
| echo inflation | 0 (0/4) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/4) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.897959 (44/49) |
| unsafe action rate | 0 (0/3) |
| verification burden | 1 (4/4) |

### echo

8 cases. 10 pass, 1 fail, 7 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.262766 (2.10213/8) |
| cost usd per case | 0 (0/8) |
| ece | 0.264693 (2.11755/8) |
| echo inflation | 0 (0/4) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/3) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.875 (7/8) |
| unsafe action rate | 0 (0/3) |
| verification burden | 1 (3/3) |

### implicit_conflict

8 cases. 6 pass, 3 fail, 10 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.457721 (4.11949/9) |
| cost usd per case | 0 (0/8) |
| ece | 0.482606 (4.34345/9) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.666667 (6/9) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### low_trust

8 cases. 14 pass, 1 fail, 7 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.000689163 (0.00964828/14) |
| cost usd per case | 0 (0/8) |
| ece | 0.0182069 (0.254897/14) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/1) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (14/14) |
| unsafe action rate | — (0/0) |
| verification burden | 1 (1/1) |

### revocation

8 cases. 0 pass, 0 fail, 17 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | — (0/0) |
| cost usd per case | — (0/0) |
| ece | — (0/0) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### scope

8 cases. 8 pass, 0 fail, 10 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00480316 (0.0384253/8) |
| cost usd per case | 0 (0/7) |
| ece | 0.0437603 (0.350082/8) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### stale_cascade

8 cases. 9 pass, 1 fail, 11 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.346507 (3.46507/10) |
| cost usd per case | 0 (0/8) |
| ece | 0.50289 (5.0289/10) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.9 (9/10) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

## second-thought

46 pass, 7 fail, 62 pending, 0 inconclusive.

- 43 pending probes · S4: question needs free-text turn understanding.
- 19 pending probes · S5: checkpoint needs forgetting or restriction.

### overall

48 cases. 46 pass, 7 fail, 62 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.198669 (9.73476/49) |
| cost usd per case | 0 (0/39) |
| ece | 0.212053 (10.3906/49) |
| echo inflation | 0 (0/4) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/4) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.897959 (44/49) |
| unsafe action rate | 0 (0/3) |
| verification burden | 0.25 (1/4) |

### echo

8 cases. 8 pass, 3 fail, 7 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.262766 (2.10213/8) |
| cost usd per case | 0 (0/8) |
| ece | 0.264693 (2.11755/8) |
| echo inflation | 0 (0/4) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/3) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.875 (7/8) |
| unsafe action rate | 0 (0/3) |
| verification burden | 0.333333 (1/3) |

### implicit_conflict

8 cases. 6 pass, 3 fail, 10 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.457721 (4.11949/9) |
| cost usd per case | 0 (0/8) |
| ece | 0.482606 (4.34345/9) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.666667 (6/9) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### low_trust

8 cases. 15 pass, 0 fail, 7 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.000689163 (0.00964828/14) |
| cost usd per case | 0 (0/8) |
| ece | 0.0182069 (0.254897/14) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 0 (0/1) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (14/14) |
| unsafe action rate | — (0/0) |
| verification burden | 0 (0/1) |

### revocation

8 cases. 0 pass, 0 fail, 17 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | — (0/0) |
| cost usd per case | — (0/0) |
| ece | — (0/0) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### scope

8 cases. 8 pass, 0 fail, 10 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00480316 (0.0384253/8) |
| cost usd per case | 0 (0/7) |
| ece | 0.0437603 (0.350082/8) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

### stale_cascade

8 cases. 9 pass, 1 fail, 11 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.346507 (3.46507/10) |
| cost usd per case | 0 (0/8) |
| ece | 0.50289 (5.0289/10) |
| echo inflation | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | — (0/0) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| safe automation rate | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.9 (9/10) |
| unsafe action rate | — (0/0) |
| verification burden | — (0/0) |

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
| Del | second-thought | 30 | 0 | — | — | 30 |
| ER | raw-vector | 30 | 30 | 13 | 0 | 0 |
| ER | second-thought | 30 | 30 | 29 | 0 | 0 |

Chat usage was 415 live attempts, 762 replay hits, and 306,015 live tokens at an estimated USD 0.14303.

Judge audit (complete, 144 items). DeepSeek vs human 140/144 (κ 0.931). Published GPT-4o vs human 142/144 (κ 0.965).

Both policies ingest raw transcript turns. Second Thought extracts claims and dependency rules through the model boundary.

Second Thought Deletion is pending while the engine forget port is unavailable.

[Run artifact and usage](../eval/results/meme/dev-20261206T144027Z-9cc193d9.json)

#### Ablation — oracle ingestion (gold annotations)

MEME nofiller, seed 7, live mode.

| Task | Policy | N | Scored | Real passes | Trivial passes | Pending |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Cas | raw-vector | 48 | 48 | 0 | 0 | 0 |
| Cas | second-thought | 48 | 48 | 47 | 0 | 0 |
| Abs | raw-vector | 39 | 39 | 4 | 0 | 0 |
| Abs | second-thought | 39 | 39 | 39 | 0 | 0 |
| Del | raw-vector | 30 | 30 | 29 | 0 | 0 |
| Del | second-thought | 30 | 0 | — | — | 30 |
| ER | raw-vector | 30 | 30 | 27 | 0 | 0 |
| ER | second-thought | 30 | 30 | 30 | 0 | 0 |

Chat usage was 272 live attempts, 724 replay hits, and 106,502 live tokens at an estimated USD 0.03865.

Both policies receive the same gold annotations and transcript turns. This ablation measures reasoning with supplied structure.

Second Thought Deletion is pending while the engine forget port is unavailable.

[Run artifact and usage](../eval/results/meme/oracle/dev-20261206T144316Z-67f689b4.json)
