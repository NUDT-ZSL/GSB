# 衍射候选反射强度放大核验

- Overall: **PASS**
- Runs audited: 38
- Master seed: `20261210`

## Checks

- PASS `one_time_attribution_and_batch_ownership`
- PASS `microbatch_window_assignment`
- PASS `amp_reference_equivalence`
- PASS `cache_window_lifecycle`
- PASS `batch_aggregation`
- PASS `stress_short_and_tail_retained`
- PASS `edge_cases_complete_without_nan`
- PASS `resource_budget`
- PASS `repeatability_and_split_invariance`

## Scenarios

- PASS `matrix`
- PASS `stress`
- PASS `edge`
- PASS `perf`

## Resource

- Time ratio: 0.967 (limit 2.5)
- Peak RSS: 427.5 MiB (limit 768 MiB)

## Reproduce

```bash
python -m diffraction_adjudicator.cli all --regenerate
```
