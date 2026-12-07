"""端到端演示：生成确定性样本并输出解码、置信、歧义、比对与投票结论。"""

import io
import os

import numpy as np
from PIL import Image

from inkjet_qc import QualityPipeline, PipelineConfig, generate_dataset
from inkjet_qc.alignment import compare_report
from inkjet_qc.errors import InkjetQCError
from inkjet_qc.storage import query_character


SEED = 20261208
FRAME_COUNT = 4
BASE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs")


def _png_bytes(image):
    buffer = io.BytesIO()
    Image.fromarray(image, mode="L").save(buffer, format="PNG", compress_level=6)
    return buffer.getvalue()


def main():
    sample_dir = os.path.join(BASE_DIR, "sample_dataset")
    run_dir = os.path.join(BASE_DIR, "qc_run")
    frames = generate_dataset(SEED, FRAME_COUNT, output_dir=sample_dir)

    re_frames = generate_dataset(SEED, FRAME_COUNT)
    identical = all(_png_bytes(a["image"]) == _png_bytes(b["image"]) for a, b in zip(frames, re_frames))
    print(f"确定性校验：同种子两次生成 PNG 逐字节一致 = {identical}")

    pipeline = QualityPipeline(PipelineConfig(beam_width=5, confidence_threshold=0.55))
    reported_batch, reported_time = frames[0]["truth"]["lines"][0]["text"].strip().split(" ", 1)
    result = pipeline.process_dataset(
        frames,
        output_dir=run_dir,
        reported_batch=reported_batch,
        reported_time=reported_time,
    )

    for record in result["frames"]:
        truth_line = frames[record["frame_index"]]["truth"]["lines"][0]
        line = record["lines"][0]
        decoded = line["decoded"]
        print("\n" + "=" * 72)
        print(f"帧 {record['frame_index']}  真值={truth_line['text']}  解码={decoded['text']}")
        print(f"片段数={line['segment_meta']['segment_count']}  原始墨迹段={line['segment_meta']['raw_run_count']}")
        for segment in line["segments"]:
            if segment["type"] == "touch_candidate":
                print(
                    f"  粘连片段 [{segment['start']},{segment['end']}] 候选切分点={segment['candidate_splits']}"
                )
        print("逐字符：", end="")
        for char in decoded["characters"]:
            flag = "*低置信*" if char["low_confidence"] else ""
            print(
                f" {char['char']}({char['confidence']:.3f}|备选{char['second_choice']['char']}){flag}",
                end="",
            )
        print()
        for ambiguity in decoded["ambiguities"]:
            print(
                f"  歧义位置#{ambiguity['char_index']} {ambiguity['primary_text']} vs "
                f"{ambiguity['alternative_text']} 分数差={ambiguity['score_gap']:.4f}"
            )

    voting = result["voting"]
    print("\n" + "=" * 72)
    print(f"多帧投票最终结果：{voting['final_text']}")
    for frame in voting["frame_vote_summary"]:
        print(f"  帧{frame['frame_index']}: {frame['text']} 平均置信={frame['mean_confidence']}")
    for divergent in voting["divergent_frames"]:
        print(f"  分歧帧 {divergent['frame_index']}：位置 {divergent['divergent_positions']}")

    comparison = result["comparison"]
    for field in (comparison["batch_result"], comparison["time_result"]):
        print(f"\n字段 {field['field']} 判定={field['verdict']} 位数不一致={field['length_mismatch']}")
        print(f"  对齐解码: {field['aligned_decoded']}")
        print(f"  对齐报工: {field['aligned_reported']}")
        for diff in field["differences"]:
            print(f"  差异 #{diff['alignment_index']} 类型={diff['type']} {diff}")

    batch_id = voting["batch_id"]
    lookups = query_character(run_dir, batch_id, char_index=0)
    print("\n字符回看（批次首字符跨帧）：")
    for item in lookups:
        print(
            f"  帧{item['frame_index']} {item['char']} 置信={item['confidence']} "
            f"低置信={item['low_confidence']} 比对={item['comparison_type']}"
        )

    print("\n异常输入业务码演示：")
    for bad_call in (
        lambda: generate_dataset(-1, 2),
        lambda: QualityPipeline(PipelineConfig(beam_width=0)),
        lambda: pipeline.process_frame(np.zeros((4, 4), dtype=np.uint8), [], "B", 0),
    ):
        try:
            bad_call()
        except InkjetQCError as exc:
            print(f"  {exc.code}: {exc.message}")
    print(f"\n报告已写入：{run_dir}")


if __name__ == "__main__":
    main()
