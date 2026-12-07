"""Ropeway visual-monitoring training orchestration kernel (stdlib only).

Modules
-------
generator   : fixed-seed generator for event streams, backfill fragments,
              node ledgers, parameter manifests, shard configs and preemptions.
sharding    : requirement 1 - tensor/TP/DP shard mapping with business-code
              rejection for non-closing or out-of-shape slice configs.
comm        : requirement 2 - gradient reduction / parameter broadcast groups,
              per-round node pairs and granularity trade-off under a budget.
ordering    : requirement 3 - event-time + arrival-order reorder, DP
              microbatch assignment and per-sample consumption records.
ledger      : append-only consumption ledger on local disk.
bounds      : requirement 4 - safe resume lower bound mid accumulation.
checkpoint  : requirement 5 - per-shard param/momentum/variance checkpoint
              saving and post-save position/checksum audit.
reference   : requirement 7 - independent reference position calculator and
              per-sample divergence attribution.
recovery    : requirement 6 - group rebuild, migration detection, selective
              state reload and recompute closure.
simulation  : deterministic training replay and the acceptance cases.
cli         : command line entry point dispatched by ``ropeway_kernel.py``.
"""

__version__ = "1.0.0"
