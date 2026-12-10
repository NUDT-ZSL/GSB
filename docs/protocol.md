# Subtitle Gate Stream Protocol v1.0

The implementation is a dependency-free C++17 streaming gate for bilingual
subtitle exchange streams. A stream is an ordered sequence of fixed-header
frames. Network chunks may split the stream at any byte; the parser keeps a
partial frame until all 18 header bytes and the declared payload arrive.

## Frame layout

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 8 | magic | ASCII `GSBSUB01` |
| 8 | 1 | version | `1` |
| 9 | 1 | type | `1=event_start`, `2=text_fragment`, `3=cancel_event` |
| 10 | 4 | event_seq | big-endian uint32 event number |
| 14 | 1 | language_id | `0=unknown`, `1=zh`, `2=en` |
| 15 | 1 | flags | reserved flags |
| 16 | 2 | payload_length | big-endian uint16 |
| 18 | N | payload | UTF-8 text for text frames; empty for start/cancel |

A frame range is `[frame_start, frame_start + 18 + payload_length)`. A text
fragment content range is its payload range
`[frame_start + 18, frame_end)`. Offsets are zero-based absolute stream bytes.

## Safety and lifecycle

- Chunk boundaries are irrelevant: byte-by-byte, mid-marker, mid-UTF-8 and
  large burst deliveries match one whole read field-for-field.
- A text fragment is screened only after its complete frame arrives and its
  payload is strict UTF-8 without U+FFFD.
- Combining marks such as `e + U+0301` stay in one UTF-8 payload. A cut inside
  their bytes cannot produce a screen decision.
- `event_start` establishes `(event_seq, language_id)` ownership. A text frame
  without a start is `unknown_owner` and creates a resend request.
- A cancel frame is event-wide and seals all language channels. Its
  `seal_boundary` is the cancel frame start. Earlier deliveries remain in the
  ledger; later frames for the canceled event are suppressed.
- Split cancel markers are buffered until complete, preventing the next event
  from being attributed to the previous event during the gap.

## Outputs

`process` writes `fragments.jsonl`, `deliveries.jsonl`, `seals.jsonl`,
`requests.jsonl` and `result.json` under `--out-dir`. The ledger includes
event sequence, language, restored text, byte start/end and UTC decision time.
`readback` reparses a ledger in a fresh process.

## Chunk modes

`whole`, `byte`, `fixed` (`--chunk-size`), `start-mid`, `utf8-mid`, `burst`,
and `plan-sizes` (`--chunk-sizes`).
