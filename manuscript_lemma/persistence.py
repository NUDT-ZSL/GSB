"""结果持久化、原子写入与回读比对（仅标准库）。"""

import hashlib
import json
import os
import tempfile

from .errors import FormatError
from .parsing import parse_versions

MAPPING_FILE = "mapping.jsonl"
REVIEW_FILE = "ambiguity_review.jsonl"
ALIGNED_FILE = "aligned_input.tsv"
SEGMENT_FILE = "segmentation.tsv"
EVAL_FILE = "evaluation.json"
MANIFEST_FILE = "run_manifest.json"


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write(directory, filename, payload):
    target = os.path.join(directory, filename)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
        os.replace(tmp_path, target)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _json_line(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def write_outputs(directory, result, input_paths):
    os.makedirs(directory, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".stage-", dir=directory)
    try:
        _write_all(staging, result, input_paths)
        for name in (
            MAPPING_FILE, REVIEW_FILE, ALIGNED_FILE, SEGMENT_FILE,
            EVAL_FILE, MANIFEST_FILE,
        ):
            os.replace(
                os.path.join(staging, name), os.path.join(directory, name)
            )
    finally:
        if os.path.isdir(staging):
            for name in os.listdir(staging):
                os.remove(os.path.join(staging, name))
            os.rmdir(staging)


def _write_all(staging, result, input_paths):
    mapping_lines = [_json_line(record) for record in result["records"]]
    _atomic_write(staging, MAPPING_FILE, "\n".join(mapping_lines) + "\n")

    review_lines = [_json_line(record) for record in result["review"]]
    _atomic_write(staging, REVIEW_FILE, "\n".join(review_lines) + "\n")

    aligned_header = (
        "token_id\tline_no\tsource_lineno\tstage\tpage\tslot\tentry_id\t"
        "version_lemma\tform\tcontext\talign_status\talign_reason"
    )
    aligned_rows = [aligned_header]
    for item in result["aligned"] + result["unaligned"]:
        aligned_rows.append(
            "\t".join(
                str(item.get(key, ""))
                for key in (
                    "token_id", "line_no", "source_lineno", "stage", "page",
                    "slot", "entry_id", "version_lemma", "form",
                )
            )
            + "\t" + " ".join(item["context"])
            + "\t" + item.get("align_status", "aligned")
            + "\t" + item.get("align_reason", "")
        )
    _atomic_write(staging, ALIGNED_FILE, "\n".join(aligned_rows) + "\n")

    seg_rows = [
        "token_id\tform\tnormalized_form\tfull_form\tsegment_kind\t"
        "segment_text\trule_id\texpansion\texpansion_rule_id\tvariant_rules"
    ]
    for record in result["records"]:
        variant_text = ";".join(
            "%s>%s:%s" % (hit["from"], hit["to"], hit["rule_id"])
            for hit in record["variant_rules"]
        )
        for seg in record["segments"]:
            seg_rows.append(
                "\t".join(
                    (
                        record["token_id"],
                        record["original_form"],
                        record["normalized_form"],
                        record["full_form"],
                        seg["kind"],
                        seg["text"],
                        seg["rule_id"],
                        seg.get("expansion", ""),
                        seg.get("expansion_rule_id", ""),
                        variant_text,
                    )
                )
            )
    _atomic_write(staging, SEGMENT_FILE, "\n".join(seg_rows) + "\n")

    _atomic_write(
        staging, EVAL_FILE,
        json.dumps(result["evaluation"], ensure_ascii=False, indent=2,
                   sort_keys=True) + "\n",
    )

    manifest = {
        "inputs": {
            name: {"path": path, "sha256": file_sha256(path)}
            for name, path in sorted(input_paths.items())
        },
        "version_snapshot": _version_snapshot(input_paths["versions"]),
        "params": result["params"],
        "record_count": len(result["records"]),
        "review_count": len(result["review"]),
    }
    _atomic_write(
        staging, MANIFEST_FILE,
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )


def _version_snapshot(path):
    entries = parse_versions(path)
    return [
        {
            "stage": entry["stage"],
            "page": entry["page"],
            "slot": entry["slot"],
            "entry_id": entry["entry_id"],
            "lemma": entry["lemma"],
        }
        for entry in sorted(
            entries,
            key=lambda item: (item["stage"], item["page"], item["slot"]),
        )
    ]


def read_mapping(directory):
    path = os.path.join(directory, MAPPING_FILE)
    if not os.path.isfile(path):
        raise FormatError(path, "mapping file not found; run the component first")
    records = []
    with open(path, "r", encoding="utf-8") as handle:
        for lineno, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise FormatError(path, "line %d invalid JSON: %s" % (lineno, exc))
    return records


def read_review(directory):
    path = os.path.join(directory, REVIEW_FILE)
    if not os.path.isfile(path):
        raise FormatError(path, "review file not found; run the component first")
    review = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                review.append(json.loads(line))
    return review


def read_manifest(directory):
    path = os.path.join(directory, MANIFEST_FILE)
    if not os.path.isfile(path):
        raise FormatError(path, "manifest not found; run the component first")
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def check_versions(directory, current_versions_path):
    manifest = read_manifest(directory)
    current = _version_snapshot(current_versions_path)
    stored = manifest["version_snapshot"]
    current_keys = {
        (item["stage"], item["page"], item["slot"]): item for item in current
    }
    stored_keys = {
        (item["stage"], item["page"], item["slot"]): item for item in stored
    }
    changed_slots = []
    for key, old in sorted(stored_keys.items()):
        new = current_keys.get(key)
        if new is None:
            changed_slots.append({"slot": key, "change": "removed", "old": old})
        elif new["lemma"] != old["lemma"] or new["entry_id"] != old["entry_id"]:
            changed_slots.append(
                {"slot": key, "change": "modified", "old": old, "new": new}
            )
    for key, new in sorted(current_keys.items()):
        if key not in stored_keys:
            changed_slots.append({"slot": key, "change": "added", "new": new})

    affected_keys = {tuple(item["slot"]) for item in changed_slots}
    records = read_mapping(directory)
    affected = []
    for record in records:
        key = (record["stage"], record["page"], record["slot"])
        if key in affected_keys:
            affected.append(
                {
                    "token_id": record["token_id"],
                    "stage": record["stage"],
                    "page": record["page"],
                    "slot": record["slot"],
                    "entry_id": record["entry_id"],
                    "form": record["original_form"],
                    "assigned_lemma": record["version_constraint"]["assigned_lemma"],
                    "needs_recheck": True,
                }
            )
    affected_lemmas = sorted(
        {
            item["old"].get("lemma", item["new"].get("lemma", ""))
            for item in changed_slots
        }
    )
    return {
        "versions_changed": bool(changed_slots),
        "changed_slots": changed_slots,
        "affected_lemmas": affected_lemmas,
        "recheck_items": affected,
    }


def query_records(directory, stage=None, page=None, lemma=None):
    records = read_mapping(directory)
    result = []
    for record in records:
        if stage and record["stage"] != stage:
            continue
        if page and record["page"] != page:
            continue
        assigned = record["version_constraint"]["assigned_lemma"]
        if lemma and lemma not in record["retained_lemmas"] and assigned != lemma:
            continue
        result.append(record)
    return result

