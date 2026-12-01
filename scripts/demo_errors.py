"""业务错误码诊断演示（业务要求 8）。

覆盖：超长报告、空段落、无缺陷令牌窗口、显存预算过小。
"""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ship_defect.data.reports import (
    Window,
    build_reports,
    build_window_dataset,
    windowize_report,
)
from ship_defect.data.vocab import LABEL2ID, PAD_ID
from ship_defect.model.layers import DefectExtractor, ModelConfig
from ship_defect.training.trainer import fit_budget
from ship_defect.utils.errors import ShipDefectError


def show(title, fn):
    print(f"\n--- {title} ---")
    try:
        fn()
    except ShipDefectError as exc:
        print(f"捕获错误码 {exc.code}: {exc.detail}")


def main():
    reports = build_reports(1, seed=0)

    show("超长报告 E_LEN_001", lambda: windowize_report(
        reports[0], window_len=16, stride=8, max_tokens=3))

    broken = build_reports(1, seed=0)
    broken[0].paragraphs.append([])
    show("空段落 E_PARA_002",
         lambda: windowize_report(broken[0], 16, 8))

    clean = Window(
        report_id="RX", window_id="RX-W00",
        token_ids=np.full(12, PAD_ID),
        labels=np.full(12, LABEL2ID["O"]),
        attention_mask=np.ones(12, dtype=np.int64),
        boundary_pos=np.array([0]),
        para_of_pos=np.zeros(12, dtype=np.int64),
        defect_pos=np.array([], dtype=np.int64),
        global_pos=np.array([0]),
        event_keys=set(),
        has_defect_token=False,
    )

    def no_defect():
        data = build_reports(2, seed=2)
        build_window_dataset(data, 10, 3, allow_no_defect=False)

    show("无缺陷令牌窗口 E_WIN_003", no_defect)

    model = DefectExtractor(ModelConfig(mode="full", d_model=12,
                                        d_hidden=24, n_layers=1))
    show("显存预算过小 E_MEM_004", lambda: fit_budget(
        model, [clean], seq_len=12, memory_budget_bytes=1,
        initial_batch_size=1))
    print("\n全部诊断演示完成。")


if __name__ == "__main__":
    main()
