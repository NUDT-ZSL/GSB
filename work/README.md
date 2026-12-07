# work 目录

- `config/`：固定随机种子、生成参数与釉色/纹样/配比词表。
- `gallery/`：参考釉片 PNG 与 `index.json`。
- `samples/`：试片描述固定样本。
- `patches/`：局部条件修改示例。
- `output/`：基线关键帧、条件记录、轨迹、SQLite、保真报告与推荐。
- `output_incremental/`：局部条件增量重生成结果与未涉帧不变证据。
- `replay/`：按配方编号与种子回放结果。

输出目录可由 `python3 -m glaze_lab generate` 等命令重建；输入目录才是固定
校准基准。新增参考图必须显式登记到 `gallery/index.json`。
