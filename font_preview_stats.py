"""Reproducible stratified-sampling analysis for font preview SLIs.

The module intentionally uses only the Python standard library.  It is the
implementation behind ``main.py`` and is also importable by the unit tests.
"""

import json
import math
import os
import sqlite3


SLI_DEFINITIONS = {
    "cache_hit_rate": {
        "label": "缓存命中率",
        "log_fields": ("cache_hit", "cache_hit_rate", "preview_cache_hit"),
    },
    "artifact_reuse_rate": {
        "label": "构建产物复用率",
        "log_fields": (
            "artifact_reuse",
            "artifact_reuse_rate",
            "build_reuse",
            "build_artifact_reused",
        ),
    },
}

VERDICT_CODES = {
    "越界": "over_budget",
    "未越界": "under_budget",
    "证据不足": "insufficient_evidence",
}


class ValidationError(Exception):
    """A complete-batch validation failure."""

    def __init__(self, code, message, layer=None):
        super().__init__(message)
        self.code = code
        self.layer = layer

    def as_dict(self):
        return {
            "code": self.code,
            "layer": self.layer,
            "message": str(self),
        }


class SnapshotError(Exception):
    """A snapshot/read failure that should be shown to the operator."""


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _as_bool(value, field_name, layer):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1) and not isinstance(value, bool):
        return bool(value)
    raise ValidationError(
        "E_LAYER",
        "字段 %s 必须是布尔值（或 0/1），层 %s 的整批日志未被装载"
        % (field_name, layer),
        layer=layer,
    )


def _canonical_sli_name(name):
    if not isinstance(name, str):
        return None
    normalized = name.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "cache_hit": "cache_hit_rate",
        "cache_hit_ratio": "cache_hit_rate",
        "preview_cache_hit_rate": "cache_hit_rate",
        "artifact_reuse": "artifact_reuse_rate",
        "build_reuse_rate": "artifact_reuse_rate",
        "build_artifact_reuse_rate": "artifact_reuse_rate",
        "artifact_reuse_ratio": "artifact_reuse_rate",
    }
    return aliases.get(normalized, normalized)


def _sli_label(sli):
    return SLI_DEFINITIONS.get(sli, {}).get("label", sli)


def _read_json_file(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        try:
            return json.load(handle)
        except json.JSONDecodeError as exc:
            raise ValidationError(
                "E_JSON",
                "无法解析 JSON 文件 %s：%s" % (path, exc),
            )


def _read_log_records(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        text = handle.read()
    stripped = text.lstrip()
    if not stripped:
        return []
    if stripped[0] == "[":
        try:
            records = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValidationError("E_JSON", "无法解析 JSON 日志数组：%s" % exc)
        if not isinstance(records, list):
            raise ValidationError("E_JSON", "日志 JSON 顶层必须是数组")
        return records

    records = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValidationError(
                "E_JSON",
                "无法解析第 %d 行 JSON 日志：%s" % (line_number, exc),
            )
        records.append(record)
    return records


def _normalise_layer_config(raw):
    """Accept a list or mapping of layers and return a stable list."""

    layers = raw.get("layers")
    top_rates = raw.get("sampling_rates")
    if top_rates is not None and not isinstance(top_rates, dict):
        raise ValidationError("E_LAYER", "sampling_rates 必须是层名到采样率的对象")

    if layers is None and top_rates is not None:
        layers = list(top_rates.keys())

    if isinstance(layers, dict):
        layer_items = []
        for name, value in layers.items():
            if isinstance(value, dict):
                item = dict(value)
                item.setdefault("name", name)
            else:
                item = {"name": name, "sampling_rate": value}
            layer_items.append(item)
    elif isinstance(layers, list):
        layer_items = layers
    else:
        raise ValidationError("E_LAYER", "config.layers 必须是数组或对象")

    normalised = []
    seen = set()
    for index, item in enumerate(layer_items):
        if isinstance(item, str):
            if top_rates is None or item not in top_rates:
                raise ValidationError(
                    "E_LAYER",
                    "层 %s 缺少 sampling_rate" % item,
                    layer=item,
                )
            name = item
            sampling_rate = top_rates[item]
        elif isinstance(item, dict):
            name = item.get("name", item.get("layer"))
            sampling_rate = item.get(
                "sampling_rate",
                item.get("sample_rate"),
            )
            if sampling_rate is None and top_rates is not None and name in top_rates:
                sampling_rate = top_rates[name]
        else:
            raise ValidationError("E_LAYER", "第 %d 个层配置格式不合法" % (index + 1))

        if not isinstance(name, str) or not name.strip():
            raise ValidationError(
                "E_LAYER",
                "第 %d 个层配置缺少合法层名" % (index + 1),
                layer="<unknown>",
            )
        name = name.strip()
        if name in seen:
            raise ValidationError(
                "E_LAYER",
                "层 %s 在采样率配置中重复声明" % name,
                layer=name,
            )
        seen.add(name)

        if not _is_number(sampling_rate) or not (0.0 < float(sampling_rate) <= 1.0):
            raise ValidationError(
                "E_LAYER",
                "层 %s 的采样率必须属于 (0,1]，实际为 %r"
                % (name, sampling_rate),
                layer=name,
            )

        normalised.append(
            {
                "name": name,
                "sampling_rate": float(sampling_rate),
                "order": index,
            }
        )

    if not normalised:
        raise ValidationError("E_LAYER", "配置没有声明任何追踪重要性层")
    return normalised


def _normalise_sli_config(raw):
    """Accept the documented SLI shape and a few convenient aliases."""

    source = raw.get("slis")
    if source is None:
        source = raw.get("sli_targets")
    if source is None:
        source = raw.get("targets")
    if source is None:
        raise ValidationError(
            "E_SLI",
            "config 必须声明 slis/sli_targets/targets",
        )

    if isinstance(source, dict):
        entries = []
        for name, value in source.items():
            if isinstance(value, dict):
                item = dict(value)
                item.setdefault("name", name)
            else:
                item = {"name": name, "target": value}
            entries.append(item)
    elif isinstance(source, list):
        entries = source
    else:
        raise ValidationError("E_SLI", "SLI 配置必须是数组或对象")

    global_tolerance = raw.get("error_tolerance")
    normalised = {}
    for index, item in enumerate(entries):
        if not isinstance(item, dict):
            raise ValidationError("E_SLI", "第 %d 个 SLI 配置格式不合法" % (index + 1))
        name = _canonical_sli_name(item.get("name", item.get("sli")))
        if name is None:
            raise ValidationError("E_SLI", "第 %d 个 SLI 缺少名称" % (index + 1))
        if name not in SLI_DEFINITIONS:
            raise ValidationError("E_SLI", "未知 SLI：%s" % name)
        if name in normalised:
            raise ValidationError("E_SLI", "SLI %s 重复声明" % name)

        target = item.get(
            "target",
            item.get(
                "threshold",
                item.get("sli_target", item.get("error_budget_threshold")),
            ),
        )
        if not _is_number(target) or not (0.0 <= float(target) <= 1.0):
            raise ValidationError(
                "E_SLI",
                "SLI %s 的 target/threshold 必须属于 [0,1]" % name,
            )

        tolerance = item.get(
            "error_tolerance",
            item.get("tolerance"),
        )
        if tolerance is None and isinstance(global_tolerance, dict):
            tolerance = global_tolerance.get(name)
        if tolerance is None and _is_number(global_tolerance):
            tolerance = global_tolerance
        if tolerance is not None and not _is_number(tolerance):
            raise ValidationError(
                "E_SLI",
                "SLI %s 的 error_tolerance 必须是数值" % name,
            )

        normalised[name] = {
            "name": name,
            "label": _sli_label(name),
            "target": float(target),
            "error_tolerance": None if tolerance is None else float(tolerance),
        }

    missing = [name for name in SLI_DEFINITIONS if name not in normalised]
    if missing:
        raise ValidationError(
            "E_SLI",
            "缺少 SLI 配置：%s" % ", ".join(missing),
        )
    return normalised


def normalise_config(raw):
    """Validate and normalise an in-memory config object."""

    if not isinstance(raw, dict):
        raise ValidationError("E_LAYER", "配置顶层必须是 JSON 对象")

    version = raw.get("config_version", raw.get("version"))
    if not isinstance(version, str) or not version.strip():
        raise ValidationError("E_CONFIG", "config_version/version 必须是非空字符串")

    confidence_level = raw.get(
        "confidence_level",
        raw.get("confidence", 0.95),
    )
    if not _is_number(confidence_level) or not (0.0 < float(confidence_level) < 1.0):
        raise ValidationError("E_CONFIG", "confidence_level 必须属于 (0,1)")

    layers = _normalise_layer_config(raw)
    slis = _normalise_sli_config(raw)

    return {
        "config_version": version.strip(),
        "confidence_level": float(confidence_level),
        "layers": layers,
        "slis": slis,
        "raw": raw,
    }


def load_config(path):
    return normalise_config(_read_json_file(path))


def load_logs_and_config(logs_path, config_path):
    """Load all log rows, then validate them as one indivisible batch."""

    config = load_config(config_path)
    records = _read_log_records(logs_path)
    rows = []
    seen_layers = set()

    for index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            raise ValidationError(
                "E_LAYER",
                "第 %d 条日志必须是 JSON 对象" % index,
                layer="<unknown>",
            )

        layer = record.get(
            "layer",
            record.get("importance_layer", record.get("trace_importance")),
        )
        if not isinstance(layer, str) or not layer.strip():
            raise ValidationError(
                "E_LAYER",
                "第 %d 条日志缺少合法层标识" % index,
                layer="<unknown>",
            )
        layer = layer.strip()
        seen_layers.add(layer)

        request_id = record.get("request_id", record.get("id"))
        if not isinstance(request_id, str) or not request_id.strip():
            raise ValidationError(
                "E_LAYER",
                "第 %d 条日志缺少合法 request_id" % index,
                layer=layer,
            )

        sampled = record.get("sampled", record.get("is_sampled"))
        if sampled is None:
            raise ValidationError(
                "E_LAYER",
                "第 %d 条日志缺少 sampled 标记" % index,
                layer=layer,
            )
        sampled = _as_bool(sampled, "sampled", layer)

        values = {}
        for sli, definition in SLI_DEFINITIONS.items():
            found = None
            for field_name in definition["log_fields"]:
                if field_name in record:
                    found = (field_name, record[field_name])
                    break
            if found is None:
                raise ValidationError(
                    "E_LAYER",
                    "第 %d 条日志缺少 %s 字段（层 %s）"
                    % (index, definition["label"], layer),
                    layer=layer,
                )
            values[sli] = _as_bool(found[1], found[0], layer)

        rows.append(
            {
                "request_id": request_id.strip(),
                "layer": layer,
                "sampled": sampled,
                SLI_DEFINITIONS["cache_hit_rate"]["log_fields"][0]: values[
                    "cache_hit_rate"
                ],
                SLI_DEFINITIONS["artifact_reuse_rate"]["log_fields"][0]: values[
                    "artifact_reuse_rate"
                ],
                "_source_index": index,
            }
        )

    declared_layers = [layer["name"] for layer in config["layers"]]
    declared = set(declared_layers)
    for layer in declared_layers:
        if layer not in seen_layers:
            raise ValidationError(
                "E_LAYER",
                "配置声明的层 %s 在日志中没有对应记录，整批拒绝" % layer,
                layer=layer,
            )
    for row in rows:
        if row["layer"] not in declared:
            raise ValidationError(
                "E_LAYER",
                "日志中的层 %s 不在配置声明范围内，整批拒绝" % row["layer"],
                layer=row["layer"],
            )

    layer_log_counts = {}
    layer_sample_counts = {}
    for row in rows:
        layer = row["layer"]
        layer_log_counts[layer] = layer_log_counts.get(layer, 0) + 1
        if row["sampled"]:
            layer_sample_counts[layer] = layer_sample_counts.get(layer, 0) + 1

    load_summary = {
        "log_count": len(rows),
        "sampled_count": sum(1 for row in rows if row["sampled"]),
        "layers": [
            {
                "layer": layer["name"],
                "sampling_rate": layer["sampling_rate"],
                "log_count": layer_log_counts.get(layer["name"], 0),
                "sample_count": layer_sample_counts.get(layer["name"], 0),
            }
            for layer in config["layers"]
        ],
    }
    return rows, config, load_summary


_MASK_64 = (1 << 64) - 1


def _mix64(value):
    value = (value + 0x9E3779B97F4A7C15) & _MASK_64
    value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & _MASK_64
    value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & _MASK_64
    return value ^ (value >> 31)


def _unit_interval(seed, layer_index, request_index, stream_index):
    value = (
        int(seed)
        + (layer_index + 1) * 0xD1B54A32D192ED03
        + (request_index + 1) * 0x9E3779B97F4A7C15
        + (stream_index + 1) * 0x94D049BB133111EB
    ) & _MASK_64
    mixed = _mix64(value)
    return mixed / 18446744073709551616.0


def _normalise_generator_spec(spec):
    if not isinstance(spec, dict):
        raise ValidationError("E_GENERATOR", "生成器 spec 顶层必须是对象")

    seed = spec.get("seed", 0)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValidationError("E_GENERATOR", "seed 必须是整数")
    version = spec.get("config_version", spec.get("version"))
    if not isinstance(version, str) or not version.strip():
        raise ValidationError("E_GENERATOR", "config_version 必须是非空字符串")

    confidence_level = spec.get("confidence_level", 0.95)
    if not _is_number(confidence_level) or not (0.0 < float(confidence_level) < 1.0):
        raise ValidationError("E_GENERATOR", "confidence_level 必须属于 (0,1)")

    raw_layers = spec.get("layers")
    if not isinstance(raw_layers, list) or not raw_layers:
        raise ValidationError("E_GENERATOR", "layers 必须是非空数组")

    layers = []
    seen = set()
    for index, item in enumerate(raw_layers):
        if not isinstance(item, dict):
            raise ValidationError("E_GENERATOR", "第 %d 个生成层必须是对象" % (index + 1))
        name = item.get("name", item.get("layer"))
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("E_GENERATOR", "第 %d 个生成层缺少层名" % (index + 1))
        name = name.strip()
        if name in seen:
            raise ValidationError("E_GENERATOR", "生成层 %s 重复" % name)
        seen.add(name)

        total = item.get("requests", item.get("total", item.get("request_count")))
        if not isinstance(total, int) or isinstance(total, bool) or total < 0:
            raise ValidationError("E_GENERATOR", "层 %s 的 requests 必须是非负整数" % name)
        sampling_rate = item.get(
            "sampling_rate",
            item.get("sample_rate"),
        )
        if not _is_number(sampling_rate) or not (0.0 < float(sampling_rate) <= 1.0):
            raise ValidationError(
                "E_GENERATOR",
                "层 %s 的 sampling_rate 必须属于 (0,1]" % name,
            )
        hit_rate = item.get(
            "cache_hit_rate",
            item.get("true_cache_hit_rate", item.get("hit_rate")),
        )
        reuse_rate = item.get(
            "artifact_reuse_rate",
            item.get("true_artifact_reuse_rate", item.get("reuse_rate")),
        )
        for label, value in (
            ("cache_hit_rate", hit_rate),
            ("artifact_reuse_rate", reuse_rate),
        ):
            if not _is_number(value) or not (0.0 <= float(value) <= 1.0):
                raise ValidationError(
                    "E_GENERATOR",
                    "层 %s 的 %s 必须属于 [0,1]" % (name, label),
                )

        layers.append(
            {
                "name": name,
                "requests": total,
                "sampling_rate": float(sampling_rate),
                "cache_hit_rate": float(hit_rate),
                "artifact_reuse_rate": float(reuse_rate),
                "force_zero_samples": bool(
                    item.get("force_zero_samples", item.get("zero_samples", False))
                ),
                "force_all_miss": bool(
                    item.get("force_all_miss", item.get("all_miss", False))
                ),
                "force_cache_miss": bool(item.get("force_cache_miss", False)),
                "force_reuse_miss": bool(item.get("force_reuse_miss", False)),
                "order": index,
            }
        )

    zero_layers = set(spec.get("zero_sample_layers", []))
    all_miss_layers = set(spec.get("all_miss_layers", []))
    omitted_layers = set(spec.get("omit_config_layers", []))

    for item in layers:
        if item["name"] in zero_layers:
            item["force_zero_samples"] = True
        if item["name"] in all_miss_layers:
            item["force_all_miss"] = True

    known = {item["name"] for item in layers}
    for layer in zero_layers | all_miss_layers | omitted_layers:
        if layer not in known:
            raise ValidationError(
                "E_GENERATOR",
                "异常参数引用了不存在的层 %s" % layer,
            )

    slis = spec.get("slis")
    if slis is None:
        slis = spec.get("sli_targets", spec.get("targets"))
    raw_config = {
        "config_version": version.strip(),
        "confidence_level": float(confidence_level),
        "layers": [
            {
                "name": item["name"],
                "sampling_rate": item["sampling_rate"],
            }
            for item in layers
            if item["name"] not in omitted_layers
        ],
        "slis": slis,
    }

    # Validate the portion of the config that is intended to be valid.
    if raw_config["layers"]:
        _normalise_layer_config(raw_config)
    if slis is not None:
        _normalise_sli_config(raw_config)

    return {
        "seed": seed,
        "config_version": version.strip(),
        "confidence_level": float(confidence_level),
        "layers": layers,
        "omitted_layers": omitted_layers,
        "config": raw_config,
    }


def generate_dataset(spec, out_dir):
    """Generate byte-stable ``logs.jsonl`` and ``config.json``."""

    normalised = _normalise_generator_spec(spec)
    records = []
    for layer in normalised["layers"]:
        for request_index in range(layer["requests"]):
            sampled = (
                _unit_interval(
                    normalised["seed"],
                    layer["order"],
                    request_index,
                    1,
                )
                < layer["sampling_rate"]
            )
            if layer["force_zero_samples"]:
                sampled = False

            cache_hit = (
                _unit_interval(
                    normalised["seed"],
                    layer["order"],
                    request_index,
                    2,
                )
                < layer["cache_hit_rate"]
            )
            artifact_reuse = (
                _unit_interval(
                    normalised["seed"],
                    layer["order"],
                    request_index,
                    3,
                )
                < layer["artifact_reuse_rate"]
            )
            if layer["force_all_miss"] or layer["force_cache_miss"]:
                cache_hit = False
            if layer["force_all_miss"] or layer["force_reuse_miss"]:
                artifact_reuse = False

            records.append(
                {
                    "artifact_reuse": artifact_reuse,
                    "cache_hit": cache_hit,
                    "layer": layer["name"],
                    "request_id": "req-%s-%06d" % (layer["name"], request_index + 1),
                    "sampled": sampled,
                }
            )

    config_text = (
        json.dumps(
            normalised["config"],
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    logs_text = "".join(
        json.dumps(
            record,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
        for record in records
    )

    os.makedirs(out_dir, exist_ok=True)
    config_path = os.path.join(out_dir, "config.json")
    logs_path = os.path.join(out_dir, "logs.jsonl")
    with open(config_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(config_text)
    with open(logs_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(logs_text)

    return {
        "config_path": config_path,
        "logs_path": logs_path,
        "config_version": normalised["config_version"],
        "log_count": len(records),
        "sampled_count": sum(1 for record in records if record["sampled"]),
    }


def _normal_cdf(value):
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def _normal_ppf(probability):
    """Inverse standard-normal CDF using the Acklam approximation."""

    if not (0.0 < probability < 1.0):
        raise ValueError("probability must be in (0,1)")

    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )

    if probability < 0.02425:
        q = math.sqrt(-2.0 * math.log(probability))
        x = (
            (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
            / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
        )
    elif probability <= 1.0 - 0.02425:
        q = probability - 0.5
        r = q * q
        x = (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
            * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
        )
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - probability))
        x = -(
            (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
            / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
        )

    # One Halley step makes the tail and central approximations consistent.
    error = _normal_cdf(x) - probability
    pdf = math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)
    if pdf > 0.0:
        u = error / pdf
        x -= u / (1.0 + 0.5 * x * u)
    return x


def _z_for_confidence(confidence_level):
    return _normal_ppf(1.0 - (1.0 - float(confidence_level)) / 2.0)


def _sample_variance(positive_count, sample_count):
    if sample_count <= 1:
        return 0.0
    ratio = float(positive_count) / float(sample_count)
    return sample_count * ratio * (1.0 - ratio) / (sample_count - 1.0)


def _clamp_unit(value):
    return max(0.0, min(1.0, float(value)))


def classify_interval(lower, upper, threshold):
    """Return the conservative three-valued interval decision."""

    lower = float(lower)
    upper = float(upper)
    threshold = float(threshold)
    if lower > threshold:
        return "越界", "over_budget"
    if upper < threshold:
        return "未越界", "under_budget"
    return "证据不足", "insufficient_evidence"


def _layer_direction(ratio, threshold, zero_sample):
    if zero_sample or ratio is None:
        return "无观测"
    if ratio > threshold:
        return "向越界"
    if ratio < threshold:
        return "向未越界"
    return "边界无方向"


def _layer_verdict_role(
    verdict,
    ratio,
    threshold,
    variance_share,
    is_dominant,
    zero_sample,
):
    if zero_sample or ratio is None:
        return "无观测，不贡献方差"
    if verdict == "证据不足":
        if variance_share <= 0.0:
            return "无显著不确定性"
        if is_dominant:
            return "主导不确定性"
        return "次要不确定性"
    if ratio > threshold:
        return "支撑越界" if verdict == "越界" else "方向相反"
    if ratio < threshold:
        return "支撑未越界" if verdict == "未越界" else "方向相反"
    return "边界无方向"


def _compute_recommendation(
    sli,
    point_estimate,
    threshold,
    z_value,
    layer_rows,
    verdict,
):
    """Recommend increasing only the highest-variance observed layer."""

    if verdict != "证据不足":
        return {
            "needed": False,
            "reachable": True,
            "sli": sli,
            "layer": None,
            "current_sampling_rate": None,
            "target_sampling_rate": None,
            "predicted_standard_error": None,
            "predicted_half_width": None,
            "threshold_distance": None,
            "estimated_additional_requests": None,
            "required_total_effective_samples": None,
            "other_layers_unchanged": True,
            "reason": "置信区间没有跨越阈值，当前结论已可判定；无需为本次判定补充采样。",
        }

    observed = [
        row
        for row in layer_rows
        if row["sample_count"] > 0 and row["variance_contribution"] > 0.0
    ]
    if point_estimate is None or not observed:
        return {
            "needed": True,
            "reachable": False,
            "sli": sli,
            "layer": None,
            "current_sampling_rate": None,
            "target_sampling_rate": None,
            "predicted_standard_error": None,
            "predicted_half_width": None,
            "threshold_distance": None,
            "estimated_additional_requests": None,
            "required_total_effective_samples": None,
            "other_layers_unchanged": True,
            "reason": "没有可用的层内方差，无法通过提高单一层采样率形成可判定区间。",
        }

    dominant = max(observed, key=lambda row: row["variance_contribution"])
    distance = abs(float(point_estimate) - float(threshold))
    current_variance = sum(row["variance_contribution"] for row in observed)
    other_variance = current_variance - dominant["variance_contribution"]
    q_squared = dominant["normalised_layer_weight"] ** 2
    within_variance = dominant["sample_variance"]
    estimated_requests = dominant["estimated_requests"]
    current_samples = dominant["sample_count"]
    current_rate = dominant["sampling_rate"]

    if distance <= 0.0 or z_value <= 0.0:
        max_se = (
            math.sqrt(
                other_variance
                + q_squared * within_variance / estimated_requests
            )
            if estimated_requests > 0.0
            else None
        )
        return {
            "needed": True,
            "reachable": False,
            "sli": sli,
            "layer": dominant["layer"],
            "current_sampling_rate": current_rate,
            "target_sampling_rate": 1.0,
            "predicted_standard_error": max_se,
            "predicted_half_width": (
                z_value * max_se if max_se is not None else None
            ),
            "threshold_distance": distance,
            "estimated_additional_requests": max(
                0,
                int(math.ceil(estimated_requests - current_samples)),
            ),
            "required_total_effective_samples": None,
            "other_layers_unchanged": True,
            "reason": (
                "点估计与阈值重合，阈值距离为 0；仅靠增大样本量不能使"
                "正态近似半宽严格小于 0。"
            ),
        }

    target_variance = (distance / z_value) ** 2
    remaining_variance = target_variance - other_variance
    if remaining_variance <= 0.0 or q_squared <= 0.0 or within_variance <= 0.0:
        max_se = (
            math.sqrt(
                other_variance
                + q_squared * within_variance / estimated_requests
            )
            if estimated_requests > 0.0
            else None
        )
        return {
            "needed": True,
            "reachable": False,
            "sli": sli,
            "layer": dominant["layer"],
            "current_sampling_rate": current_rate,
            "target_sampling_rate": 1.0,
            "predicted_standard_error": max_se,
            "predicted_half_width": (
                z_value * max_se if max_se is not None else None
            ),
            "threshold_distance": distance,
            "estimated_additional_requests": max(
                0,
                int(math.ceil(estimated_requests - current_samples)),
            ),
            "required_total_effective_samples": None,
            "other_layers_unchanged": True,
            "reason": (
                "其他层的方差已足以使半宽超过阈值距离；仅提高主导层采样率"
                "不能收敛到可判定区间。"
            ),
        }

    required_samples_float = q_squared * within_variance / remaining_variance

    def predicted_standard_error(sampling_rate):
        new_sample_count = estimated_requests * float(sampling_rate)
        if new_sample_count <= 0.0:
            return math.inf
        return math.sqrt(
            other_variance
            + q_squared * within_variance / new_sample_count
        )

    max_rate = 1.0
    max_samples = estimated_requests
    if required_samples_float > max_samples:
        max_se = predicted_standard_error(max_rate)
        max_half_width = z_value * max_se
        max_required = max(0, int(math.ceil(max_samples - current_samples)))
        return {
            "needed": True,
            "reachable": False,
            "sli": sli,
            "layer": dominant["layer"],
            "current_sampling_rate": current_rate,
            "target_sampling_rate": max_rate,
            "predicted_standard_error": max_se,
            "predicted_half_width": max_half_width,
            "threshold_distance": distance,
            "estimated_additional_requests": max_required,
            "required_total_effective_samples": int(
                math.ceil(required_samples_float)
            ),
            "other_layers_unchanged": True,
            "reason": (
                "即使 %s 层采样率提升到 100%%，预测半宽仍不小于阈值距离；"
                "仅调整该层无法收敛。建议先复核点估计或重新分配其他层预算。"
                % dominant["layer"]
            ),
        }

    # Monotone candidate search: with the estimated population fixed, a higher
    # sampling rate only lowers the dominant layer's variance term.
    low = current_rate
    high = max_rate
    if predicted_standard_error(high) >= distance / z_value:
        max_se = predicted_standard_error(high)
        return {
            "needed": True,
            "reachable": False,
            "sli": sli,
            "layer": dominant["layer"],
            "current_sampling_rate": current_rate,
            "target_sampling_rate": 1.0,
            "predicted_standard_error": max_se,
            "predicted_half_width": z_value * max_se,
            "threshold_distance": distance,
            "estimated_additional_requests": max(
                0,
                int(math.ceil(estimated_requests - current_samples)),
            ),
            "required_total_effective_samples": int(
                math.ceil(required_samples_float)
            ),
            "other_layers_unchanged": True,
            "reason": (
                "即使 %s 层采样率提升到 100%%，预测半宽仍不小于阈值距离；"
                "仅调整该层无法达到严格判定的要求。" % dominant["layer"]
            ),
        }
    for _ in range(80):
        middle = (low + high) / 2.0
        middle_half_width = z_value * predicted_standard_error(middle)
        if middle_half_width < distance:
            high = middle
        else:
            low = middle

    target_rate = min(1.0, max(current_rate, high))
    target_rate = min(1.0, math.ceil(target_rate * 1000000.0) / 1000000.0)
    target_samples = estimated_requests * target_rate
    additional_requests = max(
        0,
        int(math.ceil(target_samples - current_samples)),
    )
    if additional_requests == 0:
        additional_requests = 1

    predicted_se = predicted_standard_error(target_rate)
    predicted_half_width = z_value * predicted_se
    required_total = int(math.ceil(required_samples_float))
    if predicted_half_width >= distance:
        return {
            "needed": True,
            "reachable": False,
            "sli": sli,
            "layer": dominant["layer"],
            "current_sampling_rate": current_rate,
            "target_sampling_rate": target_rate,
            "predicted_standard_error": predicted_se,
            "predicted_half_width": predicted_half_width,
            "threshold_distance": distance,
            "estimated_additional_requests": additional_requests,
            "required_total_effective_samples": required_total,
            "other_layers_unchanged": True,
            "reason": (
                "候选采样率的预测半宽仍不小于阈值距离；"
                "仅调整 %s 层无法达到严格判定。" % dominant["layer"]
            ),
        }
    return {
        "needed": True,
        "reachable": True,
        "sli": sli,
        "layer": dominant["layer"],
        "current_sampling_rate": current_rate,
        "target_sampling_rate": target_rate,
        "predicted_standard_error": predicted_se,
        "predicted_half_width": predicted_half_width,
        "threshold_distance": distance,
        "estimated_additional_requests": additional_requests,
        "required_total_effective_samples": required_total,
        "other_layers_unchanged": True,
        "reason": (
            "%s 层当前方差贡献最大（%.2f%%），因此优先只提高该层采样率；"
            "其余层保持原采样率与权重，避免引入额外成本和新不确定性。"
            % (
                dominant["layer"],
                (
                    100.0
                    * dominant["variance_contribution"]
                    / current_variance
                    if current_variance > 0.0
                    else 0.0
                ),
            )
        ),
    }


def estimate_dataset(rows, config, confidence_level=None, config_version=None):
    """Run the complete stratified HT estimation pipeline."""

    if confidence_level is None:
        confidence_level = config["confidence_level"]
    if not _is_number(confidence_level) or not (0.0 < float(confidence_level) < 1.0):
        raise ValidationError("E_CONFIG", "confidence_level 必须属于 (0,1)")
    confidence_level = float(confidence_level)
    z_value = _z_for_confidence(confidence_level)

    declared_layers = config["layers"]
    declared_names = [item["name"] for item in declared_layers]
    for layer in declared_names:
        if not any(row["layer"] == layer for row in rows):
            raise ValidationError(
                "E_LAYER",
                "层 %s 在日志批次中缺失" % layer,
                layer=layer,
            )
    for row in rows:
        if row["layer"] not in declared_names:
            raise ValidationError(
                "E_LAYER",
                "日志层 %s 不在配置声明中" % row["layer"],
                layer=row["layer"],
            )

    sli_fields = {
        "cache_hit_rate": "cache_hit",
        "artifact_reuse_rate": "artifact_reuse",
    }
    layers = []
    total_estimated_requests = 0.0
    for declared in declared_layers:
        name = declared["name"]
        sampling_rate = declared["sampling_rate"]
        layer_rows = [row for row in rows if row["layer"] == name]
        sampled_rows = [row for row in layer_rows if row["sampled"]]
        sample_count = len(sampled_rows)
        estimated_requests = sample_count / sampling_rate
        total_estimated_requests += estimated_requests

        layer = {
            "layer": name,
            "layer_order": declared["order"],
            "sampling_rate": sampling_rate,
            "sampling_weight": 1.0 / sampling_rate,
            "sample_count": sample_count,
            "log_count": len(layer_rows),
            "estimated_requests": estimated_requests,
            "normalised_layer_weight": 0.0,
            "contribution_share": 0.0,
            "zero_sample": sample_count == 0,
            "unobserved": sample_count == 0,
            "weighted_hits": 0.0,
            "weighted_reuses": 0.0,
            "hit_ratio": None,
            "reuse_ratio": None,
            "hit_sample_variance": 0.0,
            "reuse_sample_variance": 0.0,
        }
        for sli in SLI_DEFINITIONS:
            field_name = sli_fields[sli]
            positive_count = sum(1 for row in sampled_rows if row[field_name])
            weighted_positive = positive_count * layer["sampling_weight"]
            if sample_count:
                ratio = positive_count / sample_count
                sample_variance = _sample_variance(positive_count, sample_count)
            else:
                ratio = None
                sample_variance = 0.0
            if sli == "cache_hit_rate":
                layer["weighted_hits"] = weighted_positive
                layer["hit_ratio"] = ratio
                layer["hit_sample_variance"] = sample_variance
            else:
                layer["weighted_reuses"] = weighted_positive
                layer["reuse_ratio"] = ratio
                layer["reuse_sample_variance"] = sample_variance
        layers.append(layer)

    for layer in layers:
        if total_estimated_requests > 0.0:
            share = layer["estimated_requests"] / total_estimated_requests
            if layer["sample_count"] == 0:
                share = 0.0
            layer["normalised_layer_weight"] = share
            layer["contribution_share"] = share

    zero_layers = [layer["layer"] for layer in layers if layer["zero_sample"]]
    observed_layers = [layer["layer"] for layer in layers if not layer["zero_sample"]]
    if zero_layers:
        support_note = (
            "区间仅由其余层支撑：%s；无观测层：%s"
            % (", ".join(observed_layers) or "无", ", ".join(zero_layers))
        )
    else:
        support_note = "区间由全部配置层支撑。"
    if not observed_layers:
        support_note = "所有配置层均为无观测层，无法形成有效估计区间。"

    input_summary = {
        "config_version": config_version or config["config_version"],
        "log_count": len(rows),
        "sampled_count": sum(1 for row in rows if row["sampled"]),
        "unsampled_count": sum(1 for row in rows if not row["sampled"]),
        "confidence_level": confidence_level,
        "layers": [
            {
                "layer": layer["layer"],
                "sampling_rate": layer["sampling_rate"],
                "log_count": layer["log_count"],
                "sample_count": layer["sample_count"],
            }
            for layer in layers
        ],
        "zero_sample_layers": zero_layers,
    }

    sli_results = {}
    recommendations = {}
    for sli, definition in config["slis"].items():
        weighted_positive_total = sum(
            layer["weighted_hits"]
            if sli == "cache_hit_rate"
            else layer["weighted_reuses"]
            for layer in layers
        )
        point_estimate = (
            weighted_positive_total / total_estimated_requests
            if total_estimated_requests > 0.0
            else None
        )

        variance_contributions = []
        for layer in layers:
            if layer["sample_count"] == 0:
                contribution = 0.0
            elif sli == "cache_hit_rate":
                contribution = (
                    layer["normalised_layer_weight"] ** 2
                    * layer["hit_sample_variance"]
                    / layer["sample_count"]
                )
            else:
                contribution = (
                    layer["normalised_layer_weight"] ** 2
                    * layer["reuse_sample_variance"]
                    / layer["sample_count"]
                )
            variance_contributions.append(contribution)

        variance = (
            sum(variance_contributions) if total_estimated_requests > 0.0 else None
        )
        standard_error = math.sqrt(variance) if variance is not None else None
        if point_estimate is None:
            lower = 0.0
            upper = 1.0
        else:
            lower = _clamp_unit(point_estimate - z_value * standard_error)
            upper = _clamp_unit(point_estimate + z_value * standard_error)
            if lower > upper:
                lower, upper = upper, lower

        threshold = definition["target"]
        if point_estimate is None:
            verdict, verdict_code = "证据不足", "insufficient_evidence"
        else:
            verdict, verdict_code = classify_interval(lower, upper, threshold)

        total_variance_for_share = sum(variance_contributions)
        variance_shares = [
            (
                contribution / total_variance_for_share
                if total_variance_for_share > 0.0
                else 0.0
            )
            for contribution in variance_contributions
        ]
        dominant_index = None
        for index, share in enumerate(variance_shares):
            if share > 0.0 and (
                dominant_index is None
                or share > variance_shares[dominant_index]
            ):
                dominant_index = index
        dominant_layer = (
            layers[dominant_index]["layer"]
            if dominant_index is not None
            else None
        )
        dominant_variance_share = (
            variance_shares[dominant_index]
            if dominant_index is not None
            else 0.0
        )
        layer_rows = []
        for layer_index, (layer, contribution) in enumerate(
            zip(layers, variance_contributions)
        ):
            share = variance_shares[layer_index]
            within_ratio = (
                layer["hit_ratio"]
                if sli == "cache_hit_rate"
                else layer["reuse_ratio"]
            )
            direction = _layer_direction(
                within_ratio,
                threshold,
                layer["zero_sample"],
            )
            verdict_role = _layer_verdict_role(
                verdict,
                within_ratio,
                threshold,
                share,
                layer_index == dominant_index,
                layer["zero_sample"],
            )
            layer_rows.append(
                {
                    "layer": layer["layer"],
                    "layer_order": layer["layer_order"],
                    "sampling_rate": layer["sampling_rate"],
                    "sampling_weight": layer["sampling_weight"],
                    "normalised_layer_weight": layer["normalised_layer_weight"],
                    "weight_share": layer["contribution_share"],
                    "sample_count": layer["sample_count"],
                    "log_count": layer["log_count"],
                    "estimated_requests": layer["estimated_requests"],
                    "zero_sample": layer["zero_sample"],
                    "within_layer_ratio": within_ratio,
                    "sample_variance": (
                        layer["hit_sample_variance"]
                        if sli == "cache_hit_rate"
                        else layer["reuse_sample_variance"]
                    ),
                    "variance_contribution": contribution,
                    "variance_share": share,
                    "direction": direction,
                    "verdict_role": verdict_role,
                }
            )

        recommendation = _compute_recommendation(
            sli,
            point_estimate,
            threshold,
            z_value,
            layer_rows,
            verdict,
        )
        recommendations[sli] = recommendation

        diagnostics = {
            "dominant_uncertainty_layer": dominant_layer,
            "dominant_variance_share": dominant_variance_share,
            "layers": layer_rows,
            "zero_sample_layers": zero_layers,
            "support_note": support_note,
        }
        if verdict == "证据不足":
            if recommendation["reachable"]:
                diagnostics["required_additional_effective_samples"] = (
                    recommendation["estimated_additional_requests"]
                )
                diagnostics["required_total_effective_samples"] = (
                    recommendation["required_total_effective_samples"]
                )
                diagnostics["warning"] = (
                    "%s 证据不足：主导不确定性层为 %s；"
                    "还需约 %d 个有效样本才能把预测半宽压到阈值距离以内。"
                    % (
                        definition["label"],
                        dominant_layer,
                        recommendation["estimated_additional_requests"],
                    )
                )
            else:
                diagnostics["required_additional_effective_samples"] = None
                diagnostics["required_total_effective_samples"] = None
                diagnostics["warning"] = (
                    "%s 证据不足：主导不确定性层为 %s；"
                    "当前方案无法仅通过提高该层采样率判定。"
                    % (definition["label"], dominant_layer or "无")
                )

        sli_results[sli] = {
            "name": sli,
            "label": definition["label"],
            "point_estimate": point_estimate,
            "weighted_positive_count": weighted_positive_total,
            "estimated_total_requests": total_estimated_requests,
            "standard_error": standard_error,
            "confidence_level": confidence_level,
            "z_value": z_value,
            "confidence_interval": {
                "lower": lower,
                "upper": upper,
                "width": upper - lower,
            },
            "threshold": threshold,
            "error_tolerance": definition["error_tolerance"],
            "threshold_distance": (
                abs(point_estimate - threshold)
                if point_estimate is not None
                else None
            ),
            "verdict": verdict,
            "verdict_code": verdict_code,
            "support_note": support_note,
            "layers": layer_rows,
            "diagnostics": diagnostics,
            "recommendation": recommendation,
        }

    normalised_layers = [
        {
            "layer": layer["layer"],
            "layer_order": layer["layer_order"],
            "sampling_rate": layer["sampling_rate"],
            "sampling_weight": layer["sampling_weight"],
            "normalised_layer_weight": layer["normalised_layer_weight"],
            "contribution_share": layer["contribution_share"],
            "sample_count": layer["sample_count"],
            "log_count": layer["log_count"],
            "estimated_requests": layer["estimated_requests"],
            "weighted_hits": layer["weighted_hits"],
            "weighted_reuses": layer["weighted_reuses"],
            "hit_ratio": layer["hit_ratio"],
            "reuse_ratio": layer["reuse_ratio"],
            "zero_sample": layer["zero_sample"],
            "unobserved": layer["unobserved"],
        }
        for layer in layers
    ]
    share_sum = sum(layer["contribution_share"] for layer in layers)
    share_ok = bool(observed_layers) and abs(share_sum - 1.0) <= 1e-9

    return {
        "config_version": config_version or config["config_version"],
        "confidence_level": confidence_level,
        "input_summary": input_summary,
        "normalised_layer_table": normalised_layers,
        "normalisation": {
            "contribution_share_sum": share_sum,
            "sum_is_one": share_ok,
            "basis": (
                "所有无观测层贡献记 0；份额仅在其余可观测层之间归一。"
                if zero_layers
                else "所有层均有观测，份额在全部配置层之间归一。"
            ),
        },
        "slis": sli_results,
        "recommendations": recommendations,
    }


def _json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def initialize_database(db_path):
    """Create the snapshot schema.  Safe to call repeatedly."""

    directory = os.path.dirname(os.path.abspath(db_path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS snapshots (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                config_version TEXT NOT NULL,
                confidence_level REAL NOT NULL,
                input_summary_json TEXT NOT NULL,
                config_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_snapshots_version
                ON snapshots(config_version, run_id);

            CREATE TABLE IF NOT EXISTS layer_normalisations (
                run_id INTEGER NOT NULL,
                layer TEXT NOT NULL,
                layer_order INTEGER NOT NULL,
                sampling_rate REAL NOT NULL,
                sampling_weight REAL NOT NULL,
                normalised_layer_weight REAL NOT NULL,
                contribution_share REAL NOT NULL,
                sample_count INTEGER NOT NULL,
                log_count INTEGER NOT NULL,
                estimated_requests REAL NOT NULL,
                weighted_hits REAL NOT NULL,
                weighted_reuses REAL NOT NULL,
                zero_sample INTEGER NOT NULL,
                PRIMARY KEY (run_id, layer),
                FOREIGN KEY (run_id) REFERENCES snapshots(run_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS sli_estimates (
                run_id INTEGER NOT NULL,
                sli TEXT NOT NULL,
                label TEXT NOT NULL,
                point_estimate REAL,
                standard_error REAL,
                ci_low REAL NOT NULL,
                ci_high REAL NOT NULL,
                threshold REAL NOT NULL,
                error_tolerance REAL,
                confidence_level REAL NOT NULL,
                verdict TEXT NOT NULL,
                verdict_code TEXT NOT NULL,
                support_note TEXT NOT NULL,
                dominant_layer TEXT,
                dominant_variance_share REAL NOT NULL,
                additional_effective_samples INTEGER,
                zero_sample_layers_json TEXT NOT NULL,
                PRIMARY KEY (run_id, sli),
                FOREIGN KEY (run_id) REFERENCES snapshots(run_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS layer_estimates (
                run_id INTEGER NOT NULL,
                sli TEXT NOT NULL,
                layer TEXT NOT NULL,
                layer_order INTEGER NOT NULL,
                sampling_rate REAL NOT NULL,
                sampling_weight REAL NOT NULL,
                normalised_layer_weight REAL NOT NULL,
                weight_share REAL NOT NULL,
                sample_count INTEGER NOT NULL,
                log_count INTEGER NOT NULL,
                estimated_requests REAL NOT NULL,
                weighted_positive_count REAL NOT NULL,
                within_layer_ratio REAL,
                sample_variance REAL NOT NULL,
                variance_contribution REAL NOT NULL,
                variance_share REAL NOT NULL,
                direction TEXT NOT NULL,
                verdict_role TEXT NOT NULL,
                zero_sample INTEGER NOT NULL,
                PRIMARY KEY (run_id, sli, layer),
                FOREIGN KEY (run_id) REFERENCES snapshots(run_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS sampling_recommendations (
                run_id INTEGER NOT NULL,
                sli TEXT NOT NULL,
                needed INTEGER NOT NULL,
                reachable INTEGER NOT NULL,
                suggested_layer TEXT,
                current_sampling_rate REAL,
                target_sampling_rate REAL,
                predicted_standard_error REAL,
                predicted_half_width REAL,
                threshold_distance REAL,
                estimated_additional_requests INTEGER,
                required_total_effective_samples INTEGER,
                reason TEXT NOT NULL,
                detail_json TEXT NOT NULL,
                PRIMARY KEY (run_id, sli),
                FOREIGN KEY (run_id) REFERENCES snapshots(run_id) ON DELETE CASCADE
            );
            """
        )
        connection.commit()
    finally:
        connection.close()


def save_snapshot(db_path, result, config=None):
    """Persist one complete estimation run in a single transaction."""

    initialize_database(db_path)
    config_text = _json_text(config or {})
    connection = sqlite3.connect(db_path)
    run_id = None
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            """
            INSERT INTO snapshots
                (config_version, confidence_level, input_summary_json, config_json)
            VALUES (?, ?, ?, ?)
            """,
            (
                result["config_version"],
                result["confidence_level"],
                _json_text(result["input_summary"]),
                config_text,
            ),
        )
        run_id = int(cursor.lastrowid)

        for layer in result["normalised_layer_table"]:
            connection.execute(
                """
                INSERT INTO layer_normalisations
                    (run_id, layer, layer_order, sampling_rate, sampling_weight,
                     normalised_layer_weight, contribution_share, sample_count,
                     log_count, estimated_requests, weighted_hits,
                     weighted_reuses, zero_sample)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    layer["layer"],
                    layer["layer_order"],
                    layer["sampling_rate"],
                    layer["sampling_weight"],
                    layer["normalised_layer_weight"],
                    layer["contribution_share"],
                    layer["sample_count"],
                    layer["log_count"],
                    layer["estimated_requests"],
                    layer["weighted_hits"],
                    layer["weighted_reuses"],
                    1 if layer["zero_sample"] else 0,
                ),
            )

        for sli, sli_result in result["slis"].items():
            diagnostics = sli_result["diagnostics"]
            connection.execute(
                """
                INSERT INTO sli_estimates
                    (run_id, sli, label, point_estimate, standard_error,
                     ci_low, ci_high, threshold, error_tolerance,
                     confidence_level, verdict, verdict_code, support_note,
                     dominant_layer, dominant_variance_share,
                     additional_effective_samples, zero_sample_layers_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    sli,
                    sli_result["label"],
                    sli_result["point_estimate"],
                    sli_result["standard_error"],
                    sli_result["confidence_interval"]["lower"],
                    sli_result["confidence_interval"]["upper"],
                    sli_result["threshold"],
                    sli_result["error_tolerance"],
                    sli_result["confidence_level"],
                    sli_result["verdict"],
                    sli_result["verdict_code"],
                    sli_result["support_note"],
                    diagnostics.get("dominant_uncertainty_layer"),
                    diagnostics.get("dominant_variance_share", 0.0),
                    diagnostics.get("required_additional_effective_samples"),
                    _json_text(diagnostics.get("zero_sample_layers", [])),
                ),
            )

            for layer in sli_result["layers"]:
                connection.execute(
                    """
                    INSERT INTO layer_estimates
                        (run_id, sli, layer, layer_order, sampling_rate,
                         sampling_weight, normalised_layer_weight, weight_share,
                         sample_count, log_count, estimated_requests,
                         weighted_positive_count, within_layer_ratio,
                         sample_variance, variance_contribution, variance_share,
                         direction, verdict_role, zero_sample)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        sli,
                        layer["layer"],
                        layer["layer_order"],
                        layer["sampling_rate"],
                        layer["sampling_weight"],
                        layer["normalised_layer_weight"],
                        layer["weight_share"],
                        layer["sample_count"],
                        layer["log_count"],
                        layer["estimated_requests"],
                        (
                            layer["within_layer_ratio"] * layer["sample_count"]
                            / layer["sampling_rate"]
                            if layer["within_layer_ratio"] is not None
                            else 0.0
                        ),
                        layer["within_layer_ratio"],
                        layer["sample_variance"],
                        layer["variance_contribution"],
                        layer["variance_share"],
                        layer["direction"],
                        layer["verdict_role"],
                        1 if layer["zero_sample"] else 0,
                    ),
                )

            recommendation = sli_result["recommendation"]
            connection.execute(
                """
                INSERT INTO sampling_recommendations
                    (run_id, sli, needed, reachable, suggested_layer,
                     current_sampling_rate, target_sampling_rate,
                     predicted_standard_error, predicted_half_width,
                     threshold_distance, estimated_additional_requests,
                     required_total_effective_samples, reason, detail_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    sli,
                    1 if recommendation.get("needed") else 0,
                    1 if recommendation.get("reachable") else 0,
                    recommendation.get("layer"),
                    recommendation.get("current_sampling_rate"),
                    recommendation.get("target_sampling_rate"),
                    recommendation.get("predicted_standard_error"),
                    recommendation.get("predicted_half_width"),
                    recommendation.get("threshold_distance"),
                    recommendation.get("estimated_additional_requests"),
                    recommendation.get("required_total_effective_samples"),
                    recommendation.get("reason", ""),
                    _json_text(recommendation),
                ),
            )

        connection.commit()
        return run_id
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _latest_run_id(connection, config_version):
    row = connection.execute(
        """
        SELECT run_id
          FROM snapshots
         WHERE config_version = ?
         ORDER BY run_id DESC
         LIMIT 1
        """,
        (config_version,),
    ).fetchone()
    return None if row is None else int(row[0])


def list_snapshots(db_path, config_version=None):
    initialize_database(db_path)
    connection = sqlite3.connect(db_path)
    try:
        if config_version is None:
            rows = connection.execute(
                """
                SELECT s.run_id, s.config_version, s.confidence_level,
                       s.input_summary_json, s.created_at
                  FROM snapshots s
                 WHERE s.run_id = (
                    SELECT MAX(s2.run_id)
                      FROM snapshots s2
                     WHERE s2.config_version = s.config_version
                 )
                 ORDER BY s.run_id
                """
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT run_id, config_version, confidence_level,
                       input_summary_json, created_at
                  FROM snapshots
                 WHERE config_version = ?
                 ORDER BY run_id
                """,
                (config_version,),
            ).fetchall()
    finally:
        connection.close()

    snapshots = []
    for row in rows:
        snapshots.append(
            {
                "run_id": int(row[0]),
                "config_version": row[1],
                "confidence_level": row[2],
                "input_summary": json.loads(row[3]),
                "created_at": row[4],
            }
        )
    return snapshots


def read_snapshot(db_path, config_version=None, run_id=None):
    initialize_database(db_path)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        if run_id is not None:
            row = connection.execute(
                "SELECT * FROM snapshots WHERE run_id = ?",
                (int(run_id),),
            ).fetchone()
        else:
            if config_version is None:
                row = connection.execute(
                    "SELECT * FROM snapshots ORDER BY run_id DESC LIMIT 1"
                ).fetchone()
            else:
                latest = _latest_run_id(connection, config_version)
                if latest is None:
                    row = None
                else:
                    row = connection.execute(
                        "SELECT * FROM snapshots WHERE run_id = ?",
                        (latest,),
                    ).fetchone()
        if row is None:
            target = config_version if config_version is not None else "最新"
            raise SnapshotError("没有找到版本为 %s 的快照" % target)

        selected_run_id = int(row["run_id"])
        normalised_rows = connection.execute(
            """
            SELECT * FROM layer_normalisations
             WHERE run_id = ?
             ORDER BY layer_order
            """,
            (selected_run_id,),
        ).fetchall()
        sli_rows = connection.execute(
            """
            SELECT * FROM sli_estimates
             WHERE run_id = ?
             ORDER BY rowid
            """,
            (selected_run_id,),
        ).fetchall()
        layer_rows = connection.execute(
            """
            SELECT * FROM layer_estimates
             WHERE run_id = ?
             ORDER BY sli, layer_order
            """,
            (selected_run_id,),
        ).fetchall()
        recommendation_rows = connection.execute(
            """
            SELECT * FROM sampling_recommendations
             WHERE run_id = ?
             ORDER BY rowid
            """,
            (selected_run_id,),
        ).fetchall()
    finally:
        connection.close()

    normalised_layer_table = []
    for item in normalised_rows:
        normalised_layer_table.append(
            {
                "layer": item["layer"],
                "layer_order": item["layer_order"],
                "sampling_rate": item["sampling_rate"],
                "sampling_weight": item["sampling_weight"],
                "normalised_layer_weight": item["normalised_layer_weight"],
                "contribution_share": item["contribution_share"],
                "sample_count": item["sample_count"],
                "log_count": item["log_count"],
                "estimated_requests": item["estimated_requests"],
                "weighted_hits": item["weighted_hits"],
                "weighted_reuses": item["weighted_reuses"],
                "zero_sample": bool(item["zero_sample"]),
                "unobserved": bool(item["zero_sample"]),
            }
        )

    layers_by_sli = {}
    for item in layer_rows:
        layers_by_sli.setdefault(item["sli"], []).append(
            {
                "layer": item["layer"],
                "layer_order": item["layer_order"],
                "sampling_rate": item["sampling_rate"],
                "sampling_weight": item["sampling_weight"],
                "normalised_layer_weight": item["normalised_layer_weight"],
                "weight_share": item["weight_share"],
                "sample_count": item["sample_count"],
                "log_count": item["log_count"],
                "estimated_requests": item["estimated_requests"],
                "weighted_positive_count": item["weighted_positive_count"],
                "within_layer_ratio": item["within_layer_ratio"],
                "sample_variance": item["sample_variance"],
                "variance_contribution": item["variance_contribution"],
                "variance_share": item["variance_share"],
                "direction": item["direction"],
                "verdict_role": item["verdict_role"],
                "zero_sample": bool(item["zero_sample"]),
            }
        )

    recommendations = {}
    for item in recommendation_rows:
        recommendations[item["sli"]] = json.loads(item["detail_json"])

    slis = {}
    for item in sli_rows:
        sli = item["sli"]
        slis[sli] = {
            "name": sli,
            "label": item["label"],
            "point_estimate": item["point_estimate"],
            "standard_error": item["standard_error"],
            "confidence_level": item["confidence_level"],
            "confidence_interval": {
                "lower": item["ci_low"],
                "upper": item["ci_high"],
                "width": item["ci_high"] - item["ci_low"],
            },
            "threshold": item["threshold"],
            "error_tolerance": item["error_tolerance"],
            "verdict": item["verdict"],
            "verdict_code": item["verdict_code"],
            "support_note": item["support_note"],
            "dominant_uncertainty_layer": item["dominant_layer"],
            "dominant_variance_share": item["dominant_variance_share"],
            "additional_effective_samples": item[
                "additional_effective_samples"
            ],
            "zero_sample_layers": json.loads(item["zero_sample_layers_json"]),
            "layers": layers_by_sli.get(sli, []),
            "recommendation": recommendations.get(sli, {}),
        }

    return {
        "run_id": selected_run_id,
        "config_version": row["config_version"],
        "confidence_level": row["confidence_level"],
        "input_summary": json.loads(row["input_summary_json"]),
        "config": json.loads(row["config_json"]),
        "created_at": row["created_at"],
        "normalised_layer_table": normalised_layer_table,
        "slis": slis,
    }


def compare_snapshots(db_path, old_version, new_version):
    old = read_snapshot(db_path, config_version=old_version)
    new = read_snapshot(db_path, config_version=new_version)
    side_by_side = []
    for sli in SLI_DEFINITIONS:
        old_sli = old["slis"].get(sli)
        new_sli = new["slis"].get(sli)
        if old_sli is None and new_sli is None:
            continue
        side_by_side.append(
            {
                "sli": sli,
                "label": _sli_label(sli),
                "old_verdict": None if old_sli is None else old_sli["verdict"],
                "old_ci": (
                    None
                    if old_sli is None
                    else [old_sli["confidence_interval"]["lower"], old_sli["confidence_interval"]["upper"]]
                ),
                "old_threshold": None if old_sli is None else old_sli["threshold"],
                "new_verdict": None if new_sli is None else new_sli["verdict"],
                "new_ci": (
                    None
                    if new_sli is None
                    else [new_sli["confidence_interval"]["lower"], new_sli["confidence_interval"]["upper"]]
                ),
                "new_threshold": None if new_sli is None else new_sli["threshold"],
                "verdict_changed": (
                    None
                    if old_sli is None or new_sli is None
                    else old_sli["verdict"] != new_sli["verdict"]
                ),
            }
        )
    return {
        "old": old,
        "new": new,
        "side_by_side": side_by_side,
    }


def diagnostics_view(db_path, config_version=None, run_id=None):
    snapshot = read_snapshot(
        db_path,
        config_version=config_version,
        run_id=run_id,
    )
    diagnostics = {}
    for sli, item in snapshot["slis"].items():
        layer_rows = []
        for layer in item["layers"]:
            layer_rows.append(
                {
                    "layer": layer["layer"],
                    "sampling_rate": layer["sampling_rate"],
                    "sampling_weight": layer["sampling_weight"],
                    "normalised_layer_weight": layer["normalised_layer_weight"],
                    "sample_count": layer["sample_count"],
                    "zero_sample": layer["zero_sample"],
                    "within_layer_ratio": layer["within_layer_ratio"],
                    "variance_contribution": layer["variance_contribution"],
                    "variance_share": layer["variance_share"],
                    "direction": layer["direction"],
                    "verdict_role": layer["verdict_role"],
                }
            )
        view = {
            "label": item["label"],
            "point_estimate": item["point_estimate"],
            "confidence_interval": item["confidence_interval"],
            "threshold": item["threshold"],
            "verdict": item["verdict"],
            "support_note": item["support_note"],
            "dominant_uncertainty_layer": item[
                "dominant_uncertainty_layer"
            ],
            "dominant_variance_share": item["dominant_variance_share"],
            "layers": layer_rows,
            "recommendation": item["recommendation"],
        }
        if item["verdict"] == "证据不足":
            additional = item["additional_effective_samples"]
            if additional is not None:
                view["warning"] = (
                    "%s 证据不足：主导不确定性层为 %s，还需约 %d 个有效样本；"
                    "调整采样配置前请先核对下列层内方差贡献。"
                    % (
                        item["label"],
                        item["dominant_uncertainty_layer"] or "无",
                        additional,
                    )
                )
            else:
                view["warning"] = (
                    "%s 证据不足：主导不确定性层为 %s；"
                    "当前单个层增采样不可达，需复核点估计或重新分配层预算。"
                    % (
                        item["label"],
                        item["dominant_uncertainty_layer"] or "无",
                    )
                )
        diagnostics[sli] = view

    return {
        "run_id": snapshot["run_id"],
        "config_version": snapshot["config_version"],
        "created_at": snapshot["created_at"],
        "input_summary": snapshot["input_summary"],
        "normalised_layer_table": snapshot["normalised_layer_table"],
        "slis": diagnostics,
    }
