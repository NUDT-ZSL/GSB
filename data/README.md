# Runtime database

The gateway creates `data/gateway.sqlite3` on startup. It contains:

- `nonces`: the sliding-window idempotency registrations.
- `audit_ledger`: append-only, hash-chained decision records.

The database path can be changed with `python3 run_gateway.py --db <path>`.
