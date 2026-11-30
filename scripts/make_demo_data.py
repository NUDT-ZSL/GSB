"""生成本地确定性演示数据：PGM 图像、四份清单与成本配置。

纯标准库、固定随机种子、无网络访问。清单中故意包含缺失图像、
重复路径与未登记标签条目，用于验证条目级容错。
"""

from __future__ import annotations

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
IMG = os.path.join(DATA, "images")
WIDTH = HEIGHT = 16

# (目录, 类别, 数量, 基础灰度, 梯度强度, 噪点种子)
# 类别基础灰度刻意接近，配合噪点制造边界样本，使温度校准与拒识可被观察。
SPECS = [
    ("batch1", "good", 6, 150, 6, 11),
    ("batch1", "scratch", 5, 130, 14, 23),
    ("batch2", "stain", 4, 112, 10, 37),
    ("batch2", "dent", 1, 96, 18, 41),
]


def lcg(seed: int):
    state = seed
    while True:
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        yield state


def render_pixels(base: int, gradient: int, seed: int) -> bytes:
    rng = lcg(seed)
    pixels = bytearray()
    for row in range(HEIGHT):
        for col in range(WIDTH):
            value = base + gradient * (row - HEIGHT // 2) // HEIGHT
            value += (next(rng) % 13) - 6
            pixels.append(min(255, max(0, value)))
    return bytes(pixels)


def render_noisy_pixels(base: int, gradient: int, seed: int, noise: int) -> bytes:
    rng = lcg(seed)
    pixels = bytearray()
    for row in range(HEIGHT):
        for col in range(WIDTH):
            value = base + gradient * (row - HEIGHT // 2) // HEIGHT
            value += (next(rng) % (2 * noise + 1)) - noise
            pixels.append(min(255, max(0, value)))
    return bytes(pixels)


def write_pgm(relative: str, payload: bytes) -> str:
    path = os.path.join(DATA, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(f"P5\n{WIDTH} {HEIGHT}\n255\n".encode("ascii"))
        handle.write(payload)
    return relative


def write_manifest(name: str, rows: list[tuple[str, str]]) -> None:
    with open(os.path.join(DATA, name), "w", encoding="utf-8", newline="") as handle:
        handle.write("path,label\n")
        for path, label in rows:
            handle.write(f"{path},{label}\n")


def main() -> None:
    labeled_rows: list[tuple[str, str]] = []
    all_images: list[tuple[str, str]] = []
    for batch, label, count, base, gradient, seed in SPECS:
        for index in range(count):
            relative = write_pgm(
                f"images/{batch}/{label}_{index:02d}.pgm",
                render_pixels(base + index * 3, gradient, seed + index),
            )
            row = (relative, label)
            labeled_rows.append(row)
            all_images.append(row)

    # 标注清单的三类容错条目（行号可定位，不中断整批）
    labeled_rows.append(("images/batch1/missing_file.pgm", "good"))
    labeled_rows.append((labeled_rows[0][0], "good"))
    labeled_rows.append(("images/batch2/unknown_label.pgm", "cosmic_ray"))
    write_pgm(
        "images/batch2/unknown_label.pgm",
        render_pixels(100, 10, 59),
    )
    write_manifest("labeled_manifest.csv", labeled_rows)

    # 待分类清单：从每类取部分图像，另含一条缺失图像
    target_rows = [all_images[0], all_images[6], all_images[11], all_images[15]]
    boundary = write_pgm(
        "images/batch2/boundary_case.pgm",
        render_pixels(122, 12, 73),
    )
    target_rows.append((boundary, ""))
    target_rows.append(("images/batch2/absent_target.pgm", ""))
    write_manifest("target_manifest.csv", target_rows)

    # 校准集：每类常规样本 + 高噪点歧义样本，制造非平凡温度与拒识场景
    calibration_rows = [
        all_images[1],
        all_images[2],
        all_images[7],
        all_images[8],
        all_images[12],
        all_images[13],
        all_images[15],
    ]
    calibration_rows.append(
        (
            write_pgm(
                "images/batch2/cal_noisy_scratch.pgm",
                render_noisy_pixels(134, 12, 88, noise=26),
            ),
            "scratch",
        )
    )
    # 边界样本：落在 stain/dent 之间且人工标签为 dent，代价驱动阈值将其拒识
    calibration_rows.append(
        (
            write_pgm(
                "images/batch2/cal_boundary_dent.pgm",
                render_noisy_pixels(105, 12, 99, noise=18),
            ),
            "dent",
        )
    )
    write_manifest("calibration_manifest.csv", calibration_rows)

    # 备用标注清单：仅含部分 good 样本，用于演示快照指纹不一致拒绝加载
    other_rows = [row for row in labeled_rows if row[1] == "good"][:3]
    write_manifest("other_labeled.csv", other_rows)

    with open(os.path.join(DATA, "classes.txt"), "w", encoding="utf-8") as handle:
        handle.write("# 缺陷类别表，首列用于成本语义识别\n")
        for label in ("good", "scratch", "stain", "dent"):
            handle.write(label + "\n")

    import json

    cost = {
        "good_label": "good",
        "cost_good": 10.0,
        "cost_miss": 20.0,
        "cost_reject": 1.0,
    }
    with open(os.path.join(DATA, "cost.json"), "w", encoding="utf-8") as handle:
        json.dump(cost, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    print(f"演示数据已生成于 {DATA}")


if __name__ == "__main__":
    main()
