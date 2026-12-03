"""本地 Flask 交互工作台：加载归因清单、异常记录、模型指标与光谱曲线。"""

from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from flask import Flask, jsonify, render_template, request

from .. import config as cfg
from ..curves import spectrum_curve
from ..validation import parse_float

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"


@lru_cache(maxsize=1)
def _attribution_payload() -> Dict[str, Any]:
    return cfg.load_json(cfg.ATTRIBUTION_LIST_JSON)


@lru_cache(maxsize=1)
def _anomalies_payload() -> Dict[str, Any]:
    return cfg.load_json(cfg.ANOMALIES_JSON)


@lru_cache(maxsize=1)
def _model_payload() -> Dict[str, Any]:
    return cfg.load_json(cfg.MODEL_METRICS_JSON)


@lru_cache(maxsize=1)
def _predictions_payload() -> Dict[str, Any]:
    return cfg.load_json(cfg.PREDICTIONS_JSON)


@lru_cache(maxsize=1)
def _run_summary() -> Dict[str, Any]:
    return cfg.load_json(cfg.RUN_SUMMARY_JSON)


@lru_cache(maxsize=1)
def _curves_payload() -> Dict[str, Any]:
    return cfg.load_json(cfg.CURVES_JSON)


@lru_cache(maxsize=1)
def _sample_features() -> Dict[str, Dict[str, float]]:
    features: Dict[str, Dict[str, float]] = {}
    with open(cfg.SAMPLE_CSV, "r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            parsed: Dict[str, float] = {}
            for key in cfg.FEATURE_ORDER:
                value = parse_float(row.get(key, ""))
                if value is not None:
                    parsed[key] = value
            features[row["sample_id"]] = parsed
    return features


@lru_cache(maxsize=1)
def _configs() -> Dict[str, Any]:
    return {
        "model": cfg.load_model_config(),
        "instrument": cfg.load_instrument_ranges(),
        "physical": cfg.load_physical_constraints(),
    }


def _list_summary(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "attribution_id": record["attribution_id"],
        "sample_id": record["sample_id"],
        "sample_group": record.get("sample_group", ""),
        "original_class": record["original_class"],
        "original_class_zh": record["original_class_zh"],
        "true_label": record["true_label"],
        "true_label_zh": record["true_label_zh"],
        "target_class": record["target_class"],
        "target_class_zh": record["target_class_zh"],
        "target_matches_true": record["target_matches_true"],
        "feasible": record["feasible"],
        "changed_feature_count": record["changed_feature_count"],
        "changes": record["changes"],
        "weighted_distance": record["weighted_distance"],
        "confidence_gain": record["confidence_gain"],
        "confidence_before": record["confidence_before"],
        "confidence_after": record["confidence_after"],
        "feasibility_score": record["feasibility_score"],
        "score_components": record["score_components"],
        "violation_count": record["violation_count"],
        "rejection_codes": [reason["code"] for reason in record.get("rejection_reasons", [])],
        "duplicate_count": record.get("duplicate_count", 1),
    }


def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=str(TEMPLATES_DIR),
        static_folder=str(STATIC_DIR),
    )
    app.config["JSON_AS_ASCII"] = False

    @app.route("/")
    def index() -> str:
        return render_template("index.html")

    @app.route("/api/health")
    def health() -> Any:
        return jsonify({"status": "ok", "service": "spectral-counterfactual-workbench"})

    @app.route("/favicon.ico")
    def favicon() -> Any:
        return ("", 204)

    @app.route("/api/meta")
    def meta() -> Any:
        configs = _configs()
        try:
            summary = _run_summary()
        except FileNotFoundError:
            summary = None
        try:
            attribution = _attribution_payload()
            list_summary = attribution.get("summary", {})
        except FileNotFoundError:
            list_summary = {}
        return jsonify(
            {
                "classes": configs["model"]["classes"],
                "master_seed": configs["model"]["master_seed"],
                "instrument": configs["instrument"],
                "physical": configs["physical"],
                "run_summary": summary,
                "attribution_summary": list_summary,
            }
        )

    @app.route("/api/attributions")
    def attributions() -> Any:
        payload = _attribution_payload()
        records = payload["attributions"]
        target = request.args.get("target", "all")
        original = request.args.get("original", "all")
        feasibility = request.args.get("feasible", "all")  # all | true | false
        query = (request.args.get("q") or "").strip().lower()

        filtered = []
        for record in records:
            if target != "all" and record["target_class"] != target:
                continue
            if original != "all" and record["original_class"] != original:
                continue
            if feasibility == "true" and not record["feasible"]:
                continue
            if feasibility == "false" and record["feasible"]:
                continue
            if query:
                haystack = " ".join(
                    [
                        record["attribution_id"], record["sample_id"],
                        record["original_class"], record["original_class_zh"],
                        record["target_class"], record["target_class_zh"],
                        record["true_label"], record["true_label_zh"],
                        " ".join(change["feature"] + " " + change["feature_label_zh"]
                                 for change in record["changes"]),
                    ]
                ).lower()
                if query not in haystack:
                    continue
            filtered.append(_list_summary(record))
        return jsonify(
            {
                "count": len(filtered),
                "total": len(records),
                "filters": {"target": target, "original": original, "feasible": feasibility, "q": query},
                "attributions": filtered,
            }
        )

    @app.route("/api/attributions/<attribution_id>")
    def attribution_detail(attribution_id: str) -> Any:
        payload = _attribution_payload()
        for record in payload["attributions"]:
            if record["attribution_id"] == attribution_id:
                return jsonify(record)
        return jsonify({"error": "attribution_not_found", "attribution_id": attribution_id}), 404

    @app.route("/api/anomalies")
    def anomalies() -> Any:
        payload = _anomalies_payload()
        code_filter = request.args.get("code", "all")
        anomalies_list = payload["anomalies"]
        if code_filter != "all":
            anomalies_list = [item for item in anomalies_list if item["business_code"] == code_filter]
        return jsonify({"summary": payload["summary"], "count": len(anomalies_list), "anomalies": anomalies_list})

    @app.route("/api/model")
    def model_overview() -> Any:
        return jsonify(_model_payload())

    @app.route("/api/predictions")
    def predictions() -> Any:
        payload = _predictions_payload()
        return jsonify({"class_order": payload["class_order"], "test_count": payload["test_count"],
                        "samples": payload["samples"]})

    @app.route("/api/curve/<sample_id>")
    def curve(sample_id: str) -> Any:
        curves = _curves_payload()
        if sample_id not in curves["curves"]:
            return jsonify({"error": "curve_not_found", "sample_id": sample_id}), 404
        curve_data = curves["curves"][sample_id]
        response: Dict[str, Any] = {
            "sample_id": sample_id,
            "x": curve_data["x"],
            "y_original": curve_data["y"],
            "curve_seed": curve_data.get("curve_seed"),
        }
        attribution_id = request.args.get("attr")
        if attribution_id:
            attr_payload = _attribution_payload()
            record = next((item for item in attr_payload["attributions"]
                           if item["attribution_id"] == attribution_id), None)
            allowed_samples = {record["sample_id"], *record.get("duplicate_samples", [])} if record else set()
            if record is None or sample_id not in allowed_samples:
                return jsonify({"error": "attribution_mismatch", "attribution_id": attribution_id}), 400
            features = dict(_sample_features().get(sample_id, {}))
            if not features:
                return jsonify({"error": "sample_features_not_found", "sample_id": sample_id}), 404
            for change in record["changes"]:
                features[change["feature"]] = float(change["new_value"])
            configs = _configs()
            x_array = np.asarray(curve_data["x"], dtype=float)
            noise_sigma = float(configs["model"]["dataset"]["curve_noise_sigma"])
            y_cf = spectrum_curve(
                features, x_array,
                curve_seed=curve_data.get("curve_seed"),
                noise_sigma=noise_sigma,
            )
            response["y_counterfactual"] = [round(float(v), 6) for v in y_cf]
            response["counterfactual_attribution_id"] = attribution_id
            response["cf_params"] = {key: round(float(value), 6) for key, value in features.items()}
        return jsonify(response)

    @app.route("/api/diff-report")
    def diff_report() -> Any:
        if not cfg.DIFF_REPORT_JSON.exists():
            return jsonify({"available": False})
        return jsonify({"available": True, "report": cfg.load_json(cfg.DIFF_REPORT_JSON)})

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
