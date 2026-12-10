# Component Quality Shard Protocol

## 1. Ledger and records

The ledger is authoritative for component identity and original building
position. A record's `reported_position` is diagnostic only and never used for
attribution.

Ledger rows (JSONL or a JSON list under `components`/`records`) use:

```json
{"component_id":"C-00001","position":{"building":"A","floor":3,"bay":"north"}}
```

Record rows use:

```json
{
  "component_id":"C-00001",
  "sequence":[0.12,0.0,0.74],
  "mask":[1,0,1],
  "accepted":true,
  "arrival_seq":17,
  "reported_position":{"building":"A","floor":4,"bay":"north"}
}
```

`mask` defaults to all valid. A zero mask entry, a missing mask entry, or a
non-finite sequence value cannot contribute to a weighted statistic. Repeated
rows are ranked by `(accepted, finite valid count, arrival_seq, payload digest)`;
the chosen row is used once, while the duplicate audit retains every arrival
index and the ledger position.

The accepted aliases are `accepted`, `trusted`, `adopted`, `reliable`, `采信`,
and `采信标记`. The ID aliases are `component_id`, `component`, `id`,
`构件编号`, and `构件标识`.

## 2. Inference configuration

```json
{
  "processes":[2,4],
  "micro_batches":[8,32],
  "accum_windows":[256,2048],
  "score_tolerance":1e-5,
  "shard_tolerance":1e-6,
  "grade_agreement_min":0.995,
  "runtime_limit_seconds":150,
  "memory_limit_mib":640
}
```

A CLI invocation selects one value from each tier with `--processes`,
`--micro-batch`, and `--accum-window`. Components are partitioned in ledger
order; a partition never exceeds the microbatch component cap or the accumulation
position cap except when one indivisible component itself exceeds the cap.

## 3. Shard archive

`manifest.json` contains:

```json
{
  "format":"component-quality-shards/v1",
  "component_batches":[
    {
      "batch_id":"batch-000",
      "component_start":0,
      "component_end":100,
      "component_ids":["C-00000","C-00001"]
    }
  ],
  "shards":[
    {"shard_id":"g00_s00","path":"shards/g00_s00.npz"}
  ],
  "groups":[
    {
      "group_id":"model-group-000",
      "batch_ids":["batch-000"],
      "shards":["g00_s00"],
      "model":{
        "encoder.weight":{
          "shape":[8,4],
          "dtype":"float64",
          "parts":[
            {
              "shard_id":"g00_s00",
              "key":"model.encoder.weight__part_0000",
              "flat_start":0,
              "flat_end":13
            }
          ]
        }
      },
      "optimizer":{
        "state":{"encoder.weight":{"step":12}},
        "param_groups":[],
        "tensors":{
          "optimizer.encoder.weight.exp_avg":{
            "shape":[8,4],
            "dtype":"float64",
            "parts":[]
          }
        }
      }
    }
  ]
}
```

Each tensor is flattened and split at arbitrary `flat_start`/`flat_end`
boundaries. Parts from `.npz`, `.npy`, `.pt`, `.pth`, and `.bin` files are
supported. Reconstruction requires exact coverage with no gap or overlap. The
reconstructed model and optimizer state are compared with
`model_state_dict` and `optimizer_state_dict` in the monolithic checkpoint;
the acceptance tolerance is `1e-6`.

A group owns one component-batch scope. If a required shard is missing,
undeclared, duplicated, or unreadable, that group becomes `untrusted`. Other
groups with complete archives still infer normally. Components in an untrusted
group are emitted exactly once with `status:"untrusted"`, no grade or score,
`decision:"manual_review"`, and the affected batch start/end, component IDs,
group ID, required shard IDs, and issue codes. This prevents a corrupt shard
from silently altering attribution or emitting duplicate components.

## 4. Inference output

`component_results` contains every unique ledger ID exactly once. Important
fields are:

- `position` and `position_key`: the authoritative ledger position.
- `status`: `trusted`, `untrusted`, `missing_record`, or `inference_error`.
- `decision`: `accepted` (可入库), `manual_review` (需人工复核), or
  `rejected` (拒收).
- `grade`: model class, absent for untrusted components.
- `valid_position_count`, `total_position_count`, `padding_ratio`.
- `weighted_measurement`, `weighted_score`, `weighted_contribution_sum`.
- `edge_flags`: `all_invalid`, `single_valid`, `zero_length`,
  `high_padding`, `mask_length_mismatch`, `nonfinite_values`,
  `not_adopted`, and `untrusted_shard_scope`.

`edge_batches` describes batch-level boundary conditions:
`component_count_below_micro_batch`, `all_invalid`, `single_valid`,
`all_equal_lengths`, `high_padding`, and `contains_short_record`.
`boundary_configuration` is true when any batch carries an edge flag.

`by_position` aggregates unique components by ledger position. Every row
contains component count, valid-position count, weighted contribution sums,
and accepted/manual-review/rejected counts. The three top-level verdict counts
and all position rows sum to `ledger.unique_component_count`.

## 5. Reference

`component_quality reference` recomputes all components serially from the
monolithic checkpoint with no microbatch, accumulation window, or parallel
partition. `infer_one_stepwise` is available for a position-by-position
reduction audit. The hardware-independent vectorized and stepwise reductions
differ only at float64 round-off scale, below the `1e-5` weighted-statistic
tolerance.
