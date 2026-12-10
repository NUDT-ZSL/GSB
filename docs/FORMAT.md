# AeroWX canonical bulletin format

This repository defines a deterministic, byte-oriented envelope for METAR,
TAF and SPECI-class exchanges. All offsets are zero-based and half-open:
`start` points at the first byte of the type token and `end` points one byte
after the line-feed that follows the end marker.

## Grammar

```
bulletin        := header LF escaped-body LF "=" LF
header          := type SP station [SP revision] extra-fields
type            := "METAR" | "TAF" | "SPECI"
station         := visible ASCII alphanumeric token, length 2..12
revision        := "COR" | "AMD" | "REV..." | "R<digits>"
escaped-body    := arbitrary bytes, with backslash escapes
end-marker      := an unescaped line containing exactly "="
```

For TAF, the amendment token may precede the station:

```
TAF AMD ZSPD
```

For METAR and the common short form, the revision token follows the station:

```
METAR KJFK REV0001
```

The parser records the winning revision token's absolute byte offset and
header token index. Revision-like words in the body never affect ownership.

## Escapes and UTF-8

A backslash escapes exactly the next byte:

| Input | Decoded body byte |
|---|---|
| `\|` | `|` |
| `\=` | `=` |
| `\\` | `\` |
| `\<LF>` | literal LF inside the current body line |

The parser retains an odd trailing backslash across chunk boundaries and
joins it with the first byte of the next chunk. Escaped or raw UTF-8 sequences
may also cross any number of chunk boundaries. The validator rejects invalid
sequences and reports an EOF-truncated sequence as `TRUNCATED_UTF8`.

The envelope LF immediately before the end marker is structural and is
excluded from the decoded body. A line consisting of the escaped bytes `\=`
is body text, not an end marker. A line such as `==` or `= text` is an
ambiguous marker and rejects the bulletin.

Optional empty lines are allowed before the first bulletin and between
bulletins. They are outside all recorded bulletin ranges.

## Decisions

* `accepted`: complete, valid and first occurrence of its station/revision.
* `duplicate_superseded`: a later complete occurrence of the same
  station/revision; it is retained for audit but is not broadcastable.
* `rejected`: no broadcast; the archive carries a category and original byte
  anchor so the source can be asked for a retransmission.

Duplicate resolution is deliberately deterministic: **the first complete
message wins**. The unique broadcastable set therefore equals the
station/revision set of the reference stream. Duplicates are not merged into
new synthetic records and are not all discarded: every copy remains visible
in the decision/audit stream.

## Rejection categories

| Category | Meaning |
|---|---|
| `INVALID_HEADER` | type/station/revision header cannot be parsed |
| `INCOMPLETE_HEADER` | stream ends before the header LF |
| `AMBIGUOUS_END_MARKER` | unescaped line begins with `=` but is not exactly `=` |
| `TRAILING_ESCAPE` | stream ends while waiting for the escaped byte |
| `ESCAPED_END_MARKER` | final line is `\=` and no structural marker follows |
| `TRUNCATED_UTF8` | final UTF-8 sequence is incomplete at EOF |
| `INVALID_UTF8` | continuation/range/overlong constraints fail |
| `MISSING_END_MARKER` | a following valid header proves the prior bulletin incomplete |
| `STRAY_BYTES` | nonblank data does not begin a known bulletin header |
| `REORDER_GAP` | offset-based feed finishes with an unfilled gap |

## Wire offsets and out-of-order delivery

`Gateway::receive(offset, data, size)` accepts original wire offsets. A
contiguous span takes the zero-copy path. A span beyond the next expected
offset is queued until the gap is filled. The default reorder window is
24 MiB, keeping memory bounded below the 192 MiB process limit. Exact
non-overlapping partitions are expected; overlapping prefixes are ignored.

## Boundary archive

`--audit FILE` writes bounded JSONL retention:

* hard upper bound: 8 MiB;
* ordinary details are trimmed to the most recent 2000 records after the
  soft cap is reached;
* rejected anchors are kept separately, also bounded;
* each detail includes original start/end/body ranges, marker byte,
  revision anchor and rule, decision, duplicate target, rejection
  category/anchor, and resolution policy;
* the header includes pending anchors and the final pending count.

`--records FILE` is an optional full verification export, not the bounded
long-term archive.

## Split profiles

| Profile | Logical chunks |
|---|---|
| `byte` | one byte per logical chunk |
| `escape` | a boundary after every backslash |
| `utf8` | a boundary immediately after every multibyte lead byte |
| `burst` | 512 KiB contiguous blocks |
| `junction` | boundaries at each reference bulletin start/end |

Adjacent one-byte/escape/UTF-8 logical chunks are coalesced into contiguous
kernel spans. Their logical chunk counts are retained for the throughput
summary and per-chunk amortized timing. This removes artificial
per-callback overhead without changing byte order, parser state, record
contents or offsets. The public one-byte API still exists and is exercised
byte-by-byte by tests.
