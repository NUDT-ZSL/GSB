"""全量/增量计算编排（业务要求 7）。

增量策略：
- 以实验归一化内容的 sha256 作为内容指纹；未变化实验的中间结果直接从 SQLite 回读复用。
- 新增、变更、删除实验只会令其所属数据版本分组变脏；差异表按脏版本替换，
  未涉及版本的 canonical_json 行保持不变。
- 推荐排序依赖全部可比实验，因此随受影响实验重算，但其输入与算法与全量完全一致，
  在相同输入下输出逐项相等。
"""

import json
import os

from .alignment import build_alignment_map, build_common_time_grid
from .anomalies import detect_all
from .compare import build_difference_table, build_version_switch_attribution
from .downsample import downsample_experiment
from .ingest import load_manifest, parse_manifest
from .models import canonical
from .ranking import build_ranking
from . import storage


def compute_bundle(
    experiments,
    budget,
    eval_window=1.0,
    anomaly_params=None,
):
    anomaly_params = anomaly_params or {}
    alignment_maps = {
        experiment.experiment_id: build_alignment_map(experiment)
        for experiment in experiments
    }
    downsampling = {
        experiment.experiment_id: downsample_experiment(
            experiment, budget=budget, eval_window=eval_window
        )
        for experiment in experiments
    }
    anomalies = detect_all(experiments, **anomaly_params)
    common_grid = build_common_time_grid(experiments)
    differences = build_difference_table(experiments, common_grid, anomalies)
    version_switches = build_version_switch_attribution(
        experiments, common_grid
    )
    ranking = build_ranking(experiments, common_grid, anomalies, differences)
    return {
        "experiments": [experiment.to_dict() for experiment in experiments],
        "alignment_maps": alignment_maps,
        "downsampling": downsampling,
        "anomalies": anomalies,
        "common_grid": common_grid,
        "differences": differences,
        "version_switch_differences": version_switches,
        "ranking": ranking,
    }


def _load_cached_experiment(connection, experiment_id):
    row = connection.execute(
        "SELECT canonical_json FROM experiments WHERE experiment_id = ?",
        (experiment_id,),
    ).fetchone()
    if row is None:
        return None
    return json.loads(row[0])


def run(
    manifest_path,
    db_path,
    budget,
    report_path=None,
    eval_window=1.0,
    anomaly_params=None,
    full_rebuild=False,
    verify=True,
):
    manifest = load_manifest(manifest_path)
    fresh_experiments = parse_manifest(manifest)
    fresh_by_id = {item.experiment_id: item for item in fresh_experiments}

    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    connection = storage.connect(db_path)
    try:
        if full_rebuild:
            connection.executescript(
                """
                DELETE FROM experiments;
                DELETE FROM alignment_maps;
                DELETE FROM downsampling;
                DELETE FROM anomalies;
                DELETE FROM differences;
                DELETE FROM version_switch_differences;
                DELETE FROM ranking;
                DELETE FROM run_meta;
                """
            )

        old_hashes = storage.stored_hashes(connection)
        new_hashes = {
            experiment.experiment_id: experiment.content_hash
            for experiment in fresh_experiments
        }
        removed = sorted(set(old_hashes) - set(new_hashes))
        changed_or_new = sorted(
            experiment_id
            for experiment_id, content_hash in new_hashes.items()
            if old_hashes.get(experiment_id) != content_hash
        )
        dirty_versions = set()
        for experiment_id in changed_or_new:
            dirty_versions.add(fresh_by_id[experiment_id].data_version)
        for experiment_id in removed:
            old_row = connection.execute(
                "SELECT data_version FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if old_row is not None:
                dirty_versions.add(old_row[0])
            storage.delete_experiment(connection, experiment_id)

        experiments_for_compute = []
        if changed_or_new:
            experiments_for_compute.extend(
                fresh_by_id[experiment_id] for experiment_id in changed_or_new
            )
        cached_ids = [
            experiment_id
            for experiment_id in new_hashes
            if experiment_id not in changed_or_new
        ]
        cached_dicts = []
        for experiment_id in sorted(cached_ids):
            cached = _load_cached_experiment(connection, experiment_id)
            if cached is None:
                experiments_for_compute.append(fresh_by_id[experiment_id])
                dirty_versions.add(fresh_by_id[experiment_id].data_version)
            else:
                cached_dicts.append(cached)

        partial_bundle = None
        if experiments_for_compute:
            partial_bundle = compute_bundle(
                experiments_for_compute,
                budget=budget,
                eval_window=eval_window,
                anomaly_params=anomaly_params,
            )
            for index, experiment in enumerate(
                partial_bundle["experiments"]
            ):
                experiment_id = experiment["experiment_id"]
                storage.replace_experiment_artifacts(
                    connection,
                    experiment,
                    partial_bundle["alignment_maps"][experiment_id],
                    partial_bundle["downsampling"][experiment_id],
                    partial_bundle["anomalies"][experiment_id],
                )

        full_bundle = compute_bundle(
            fresh_experiments,
            budget=budget,
            eval_window=eval_window,
            anomaly_params=anomaly_params,
        )

        storage.replace_difference_rows(
            connection, "within_version", full_bundle["differences"]
        )
        storage.replace_version_switch_rows(
            connection, full_bundle["version_switch_differences"]
        )
        storage.replace_ranking(connection, full_bundle["ranking"])
        connection.commit()

        mismatches = []
        if verify:
            mismatches = storage.verify_roundtrip(connection, full_bundle)
        if mismatches:
            raise RuntimeError(
                "SQLite 回读与内存结果不一致: " + ",".join(mismatches)
            )

        if report_path is not None:
            from .report import write_report

            write_report(
                report_path,
                full_bundle,
                incremental={
                    "changed_or_new": changed_or_new,
                    "removed": removed,
                    "dirty_data_versions": sorted(dirty_versions),
                    "reused_cached_experiments": sorted(cached_ids),
                    "full_rebuild": bool(full_rebuild),
                },
            )
        full_bundle["incremental"] = {
            "changed_or_new": changed_or_new,
            "removed": removed,
            "dirty_data_versions": sorted(dirty_versions),
            "reused_cached_experiments": sorted(cached_ids),
            "full_rebuild": bool(full_rebuild),
        }
        return full_bundle
    finally:
        connection.close()


def bundle_fingerprint(bundle):
    """供测试比较两次运行是否逐项相等的稳定指纹。"""
    comparable = {
        key: value
        for key, value in bundle.items()
        if key != "incremental"
    }
    return canonical(comparable).hex()

