"""固定种子生成合成宠物首帧与配套行为描述文本。

用法：python scripts/generate_sample_data.py --seed 42 --out sample_data
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


SAMPLE_TEXTS = [
    "猫从坐姿起身向画面右侧行走并转头，持续12帧",
    "狗缓慢向画面左下方小跑，持续10帧",
    "猫保持坐姿不动，持续8帧",
    "兔子大步向画面右上跳跃，持续9帧",
]


def make_first_frame(seed: int, width: int = 256, height: int = 192) -> Image.Image:
    rng = np.random.default_rng(seed)
    image = Image.new("RGB", (width, height), color=(214, 205, 190))
    draw = ImageDraw.Draw(image)

    # 背景色块：墙面、地板与地毯
    draw.rectangle([0, 0, width, int(height * 0.62)], fill=(196, 214, 228))
    draw.rectangle(
        [0, int(height * 0.62), width, height], fill=(214, 205, 190)
    )
    # 地毯使用绿色系，与宠物随机色（红色/蓝色主导）保持足够距离
    rug_color = (96, 138, 92)
    # 地毯与宠物脚部留出背景间隙，保证两者是独立连通域
    rug_x0, rug_y0 = width // 8, int(height * 0.86)
    draw.ellipse(
        [rug_x0, rug_y0, width - rug_x0, height - 8],
        fill=rug_color,
    )

    # 固定暖橙色宠物主体，与冷绿色地毯、蓝墙、米色地板均保持足够色差
    pet_color = (206, 124, 64)
    belly_color = tuple(min(255, c + 45) for c in pet_color)
    cx = int(width * (0.35 + rng.uniform(-0.05, 0.05)))
    cy = int(height * 0.58)
    body_w, body_h = 62, 44

    # 椭圆身体 + 矩形四肢
    draw.rounded_rectangle(
        [cx - body_w // 2, cy - body_h // 2 + 10,
         cx + body_w // 2, cy + body_h // 2 + 10],
        radius=16,
        fill=pet_color,
    )
    for leg_x in (-20, -8, 8, 20):
        draw.rectangle(
            [cx + leg_x - 4, cy + body_h // 2,
             cx + leg_x + 4, cy + body_h // 2 + 16],
            fill=tuple(max(0, c - 30) for c in pet_color),
        )

    # 椭圆头部与耳朵
    head_r = 18
    head_cx, head_cy = cx + body_w // 2 - 6, cy - body_h // 2
    draw.ellipse(
        [head_cx - head_r, head_cy - head_r,
         head_cx + head_r, head_cy + head_r],
        fill=pet_color,
    )
    draw.polygon(
        [(head_cx - 12, head_cy - 12), (head_cx - 6, head_cy - 26),
         (head_cx - 2, head_cy - 12)],
        fill=pet_color,
    )
    draw.polygon(
        [(head_cx + 2, head_cy - 12), (head_cx + 8, head_cy - 26),
         (head_cx + 12, head_cy - 12)],
        fill=pet_color,
    )
    draw.ellipse(
        [head_cx - 8, head_cy + 2, head_cx + 10, head_cy + 12],
        fill=belly_color,
    )

    # 毛色纹理斑点，丰富直方图
    for _ in range(40):
        px = int(rng.integers(cx - body_w // 2, cx + body_w // 2))
        py = int(rng.integers(cy - body_h // 2 + 8, cy + body_h // 2 + 8))
        shade = tuple(max(0, min(255, c + int(rng.integers(-25, 26))))
                      for c in pet_color)
        draw.point((px, py), fill=shade)
    return image


def main() -> None:
    parser = argparse.ArgumentParser(description="生成合成宠物首帧样本")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=str, default="sample_data")
    parser.add_argument("--width", type=int, default=256)
    parser.add_argument("--height", type=int, default=192)
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    image = make_first_frame(args.seed, args.width, args.height)
    image_path = out_dir / f"first_frame_seed{args.seed}.png"
    image.save(image_path, format="PNG")

    manifest = {
        "seed": args.seed,
        "image_path": str(image_path),
        "behavior_texts": SAMPLE_TEXTS,
        "default_text": SAMPLE_TEXTS[0],
    }
    with (out_dir / "sample_manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    print(f"已生成合成首帧：{image_path}")
    print(f"样本清单：{out_dir / 'sample_manifest.json'}")


if __name__ == "__main__":
    main()
