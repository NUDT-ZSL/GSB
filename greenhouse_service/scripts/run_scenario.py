"""独立校验脚本：驱动样本事件序列并与参考状态机比对，无需真实并发负载。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from app.main import app


def main():
    with TestClient(app) as client:
        report = client.post("/scenario/run").json()
        verification = client.get("/verify").json()

    for entry in report["event_log"]:
        if "cancel" in entry:
            print(
                f"seq={entry['seq']} cancel {entry['cancel']}: "
                f"status={entry['status']} branch={entry['branch']}"
            )
    for sid, detail in report["statements"].items():
        ledger = detail["resource_ledger"]
        consistency = detail["consistency"]
        print(
            f"{sid}: status={detail['status']} "
            f"ledger_balanced={ledger['balanced']} "
            f"consistency={consistency['conclusion']}"
        )
    print(f"verify: {verification['status']} deviations={len(verification['deviations'])}")
    if verification["deviations"]:
        print(json.dumps(verification["deviations"], ensure_ascii=False, indent=2))
        sys.exit(1)


if __name__ == "__main__":
    main()
