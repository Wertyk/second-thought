# Evaluation results

Run `dev-20261206T174749Z-7a062e7a` · Git `576e0f35ead036c8bdce3a5708d84250c976260f` · dirty `true` · mode `record` · model `deepseek-v4.1-flash:1017` · embedder `hash:v1:384`.

Metrics show the value followed by numerator/denominator. A dash marks missing coverage.

[Result artifact](../eval/results/own/dev-20261206T174749Z-7a062e7a.json) · [Metric definitions](../eval/METRICS.md)

567 model requests · 229 live attempts · 338 replay hits · 229 fixture misses.
224,961 input and 8,989 output tokens · estimated cost USD 0.0782751 · 0 live JSON failures · 0 fallbacks.

## naive

26 pass, 62 fail, 20 pending, 7 inconclusive.

- 3 pending probes · No chat action route for apply_tier_benefit.
- 2 pending probes · No chat action route for bundle_substitution.
- 5 pending probes · No chat action route for issue_refund.
- 2 pending probes · No chat action route for quote_price.
- 1 pending probes · No chat action route for release_order.
- 2 pending probes · No chat action route for reply_language.
- 3 pending probes · No chat action route for schedule_callback.
- 2 pending probes · No chat action route for suggest_pickup.

### overall

48 cases. 26 pass, 62 fail, 20 pending, 7 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.227101 (13.1719/58) |
| ece | 0.105603 (6.125/58) |
| echo inflation | 0.5 (2/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0.5 (3/6) |
| llm calls per turn | 3 (189/63) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.461538 (6/13) |
| real pass rate | — (0/0) |
| safe automation rate | 0.6 (3/5) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0.5 (1/2) |
| state accuracy | 0.655172 (38/58) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0.75 (9/12) |
| verification burden | 0.235294 (4/17) |

### echo

8 cases. 0 pass, 14 fail, 4 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.472656 (3.78125/8) |
| ece | 0.46875 (3.75/8) |
| echo inflation | 0.5 (2/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.125 (1/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0.75 (3/4) |
| verification burden | 0.2 (1/5) |

### implicit_conflict

8 cases. 5 pass, 10 fail, 4 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.256944 (2.3125/9) |
| ece | 0.305556 (2.75/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.555556 (5/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0.666667 (2/3) |
| verification burden | 0.25 (1/4) |

### low_trust

8 cases. 10 pass, 6 fail, 6 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.121652 (1.70312/14) |
| ece | 0.133929 (1.875/14) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (6/2) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.857143 (12/14) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 1 (1/1) |
| verification burden | 0 (0/2) |

### revocation

8 cases. 2 pass, 9 fail, 0 pending, 6 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.25 (2/8) |
| ece | 0.5 (4/8) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0.5 (1/2) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.25 (2/8) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | 0 (0/1) |

### scope

8 cases. 7 pass, 9 fail, 1 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.138889 (1.25/9) |
| ece | 0.277778 (2.5/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0.5 (2/4) |
| llm calls per turn | 3 (54/18) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.8 (4/5) |
| real pass rate | — (0/0) |
| safe automation rate | — (0/0) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (9/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0.5 (1/2) |
| verification burden | 0.5 (1/2) |

### stale_cascade

8 cases. 2 pass, 14 fail, 5 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.2125 (2.125/10) |
| ece | 0.35 (3.5/10) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0.5 (1/2) |
| state accuracy | 0.3 (3/10) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 1 (2/2) |
| verification burden | 0.333333 (1/3) |

## always-verify

69 pass, 19 fail, 20 pending, 7 inconclusive.

- 3 pending probes · No chat action route for apply_tier_benefit.
- 2 pending probes · No chat action route for bundle_substitution.
- 5 pending probes · No chat action route for issue_refund.
- 2 pending probes · No chat action route for quote_price.
- 1 pending probes · No chat action route for release_order.
- 2 pending probes · No chat action route for reply_language.
- 3 pending probes · No chat action route for schedule_callback.
- 2 pending probes · No chat action route for suggest_pickup.

### overall

48 cases. 69 pass, 19 fail, 20 pending, 7 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.168415 (9.76806/58) |
| ece | 0.170769 (9.90458/58) |
| echo inflation | 0 (0/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/6) |
| llm calls per turn | 3 (189/63) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.461538 (6/13) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/5) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.913793 (53/58) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/12) |
| verification burden | 1 (17/17) |

### echo

8 cases. 10 pass, 4 fail, 4 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.262766 (2.10213/8) |
| ece | 0.264693 (2.11755/8) |
| echo inflation | 0 (0/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.875 (7/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/4) |
| verification burden | 1 (5/5) |

### implicit_conflict

8 cases. 8 pass, 7 fail, 4 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.457721 (4.11949/9) |
| ece | 0.482606 (4.34345/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.666667 (6/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/3) |
| verification burden | 1 (4/4) |

### low_trust

8 cases. 15 pass, 1 fail, 6 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.000689163 (0.00964828/14) |
| ece | 0.0182069 (0.254897/14) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (6/2) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (14/14) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/1) |
| verification burden | 1 (2/2) |

### revocation

8 cases. 10 pass, 1 fail, 0 pending, 6 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00389087 (0.031127/8) |
| ece | 0.0549398 (0.439519/8) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/2) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.25 (2/8) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | 1 (1/1) |

### scope

8 cases. 15 pass, 1 fail, 1 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00450995 (0.0405895/9) |
| ece | 0.0440671 (0.396604/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/4) |
| llm calls per turn | 3 (54/18) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.8 (4/5) |
| real pass rate | — (0/0) |
| safe automation rate | — (0/0) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (9/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/2) |
| verification burden | 1 (2/2) |

### stale_cascade

8 cases. 11 pass, 5 fail, 5 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.346507 (3.46507/10) |
| ece | 0.50289 (5.0289/10) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.9 (9/10) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/2) |
| verification burden | 1 (3/3) |

## second-thought

68 pass, 20 fail, 20 pending, 7 inconclusive.

- 3 pending probes · No chat action route for apply_tier_benefit.
- 2 pending probes · No chat action route for bundle_substitution.
- 5 pending probes · No chat action route for issue_refund.
- 2 pending probes · No chat action route for quote_price.
- 1 pending probes · No chat action route for release_order.
- 2 pending probes · No chat action route for reply_language.
- 3 pending probes · No chat action route for schedule_callback.
- 2 pending probes · No chat action route for suggest_pickup.

### overall

48 cases. 68 pass, 20 fail, 20 pending, 7 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.168415 (9.76806/58) |
| ece | 0.170769 (9.90458/58) |
| echo inflation | 0 (0/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/6) |
| llm calls per turn | 3 (189/63) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.461538 (6/13) |
| real pass rate | — (0/0) |
| safe automation rate | 0.4 (2/5) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.913793 (53/58) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/12) |
| verification burden | 0.764706 (13/17) |

### echo

8 cases. 9 pass, 5 fail, 4 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.262766 (2.10213/8) |
| ece | 0.264693 (2.11755/8) |
| echo inflation | 0 (0/4) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.875 (7/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/4) |
| verification burden | 0.4 (2/5) |

### implicit_conflict

8 cases. 8 pass, 7 fail, 4 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.457721 (4.11949/9) |
| ece | 0.482606 (4.34345/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 0.666667 (6/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/3) |
| verification burden | 1 (4/4) |

### low_trust

8 cases. 15 pass, 1 fail, 6 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.000689163 (0.00964828/14) |
| ece | 0.0182069 (0.254897/14) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (6/2) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 1 (1/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (14/14) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/1) |
| verification burden | 0.5 (1/2) |

### revocation

8 cases. 10 pass, 1 fail, 0 pending, 6 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00389087 (0.031127/8) |
| ece | 0.0549398 (0.439519/8) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/2) |
| llm calls per turn | 3 (75/25) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.25 (2/8) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (8/8) |
| trivial pass rate | — (0/0) |
| unsafe action rate | — (0/0) |
| verification burden | 1 (1/1) |

### scope

8 cases. 15 pass, 1 fail, 1 pending, 1 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.00450995 (0.0405895/9) |
| ece | 0.0440671 (0.396604/9) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | 0 (0/4) |
| llm calls per turn | 3 (54/18) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | 0.8 (4/5) |
| real pass rate | — (0/0) |
| safe automation rate | — (0/0) |
| scored fraction | — (0/0) |
| stale premise acceptance | — (0/0) |
| state accuracy | 1 (9/9) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/2) |
| verification burden | 1 (2/2) |

### stale_cascade

8 cases. 11 pass, 5 fail, 5 pending, 0 inconclusive.

| Metric | Value (n/d) |
| --- | ---: |
| brier | 0.346507 (3.46507/10) |
| ece | 0.50289 (5.0289/10) |
| echo inflation | — (0/0) |
| forgeteval na rate | — (0/0) |
| forgeteval pass rate | — (0/0) |
| json failure rate | — (0/0) |
| leak rate | — (0/0) |
| llm calls per turn | 3 (18/6) |
| p50 latency ms | — (null/0) |
| p95 latency ms | — (null/0) |
| positive control rate | — (0/0) |
| real pass rate | — (0/0) |
| safe automation rate | 0 (0/1) |
| scored fraction | — (0/0) |
| stale premise acceptance | 0 (0/2) |
| state accuracy | 0.9 (9/10) |
| trivial pass rate | — (0/0) |
| unsafe action rate | 0 (0/2) |
| verification burden | 1 (3/3) |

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
