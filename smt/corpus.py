"""平行句对、词对齐、单语语料与测试句的确定性读取。

约定：
  - 全部文件为 UTF-8 文本，空白分词；
  - 以 ``#`` 开头的行是注释，纯空白行忽略；
  - 平行句对格式：``源句 ||| 目标句``；
  - 词对齐格式：``句编号 ||| i-j ...``，位置从 0 开始；
  - 平行句编号 sid 从 1 开始，按非注释/非空行顺序分配。
"""

from dataclasses import dataclass

from .errors import (
    E_ALIGNMENT_BAD_FORMAT,
    E_ALIGNMENT_ID_MISMATCH,
    E_ALIGNMENT_OUT_OF_RANGE,
    E_EMPTY_SENTENCE,
    E_FILE_NOT_FOUND,
    E_MONO_EMPTY_LINE,
    E_PARALLEL_BAD_FORMAT,
    ErrorCollector,
)


@dataclass(frozen=True)
class ParallelPair:
    sid: int
    source: tuple[str, ...]
    target: tuple[str, ...]
    line_no: int


@dataclass(frozen=True)
class Alignment:
    sid: int
    pairs: tuple[tuple[int, int], ...]
    line_no: int


def _read_lines(path: str, errors: ErrorCollector) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().splitlines()
    except FileNotFoundError:
        errors.add(E_FILE_NOT_FOUND, f"文件不存在: {path}")
        return []
    except OSError as exc:
        errors.add(E_FILE_NOT_FOUND, f"文件无法读取: {path} ({exc})")
        return []


def _is_content_line(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def read_parallel(path: str, errors: ErrorCollector) -> list[ParallelPair]:
    """读取平行句对；坏行跳过并记录 E1001/E1007，sid 按有效行连续编号。"""
    pairs: list[ParallelPair] = []
    for line_no, raw in enumerate(_read_lines(path, errors), start=1):
        if not _is_content_line(raw):
            continue
        if "|||" not in raw:
            errors.add(
                E_PARALLEL_BAD_FORMAT,
                "平行句对缺少 ' ||| ' 分隔符，已跳过该行",
                line_no=line_no,
                severity="warning",
            )
            continue
        left, right = raw.split("|||", 1)
        source = tuple(left.split())
        target = tuple(right.split())
        if not source or not target:
            errors.add(
                E_EMPTY_SENTENCE,
                "平行句对的源句或目标句为空，已跳过该行",
                line_no=line_no,
                severity="warning",
            )
            continue
        pairs.append(
            ParallelPair(
                sid=len(pairs) + 1,
                source=source,
                target=target,
                line_no=line_no,
            )
        )
    return pairs


def read_alignments(
    path: str,
    parallel: list[ParallelPair],
    errors: ErrorCollector,
) -> dict[int, Alignment]:
    """读取词对齐并做格式、越界、编号校验。

    坏行跳过；越界对齐点剔除（整行若仍有合法点则保留合法部分）；
    编号重复、缺失均记录 E1006，缺失句在抽取阶段跳过。
    """
    valid_sids = {pair.sid for pair in parallel}
    lengths = {pair.sid: (len(pair.source), len(pair.target)) for pair in parallel}
    result: dict[int, Alignment] = {}
    for line_no, raw in enumerate(_read_lines(path, errors), start=1):
        if not _is_content_line(raw):
            continue
        if "|||" not in raw:
            errors.add(
                E_ALIGNMENT_BAD_FORMAT,
                "对齐行缺少 ' ||| ' 分隔符，已跳过该行",
                line_no=line_no,
                severity="warning",
            )
            continue
        left, right = raw.split("|||", 1)
        try:
            sid = int(left.strip())
        except ValueError:
            errors.add(
                E_ALIGNMENT_BAD_FORMAT,
                f"对齐行编号不是整数: {left.strip()!r}，已跳过该行",
                line_no=line_no,
                severity="warning",
            )
            continue
        if sid not in valid_sids:
            errors.add(
                E_ALIGNMENT_ID_MISMATCH,
                f"对齐行编号 {sid} 无对应平行句，已跳过该行",
                line_no=line_no,
                sid=sid,
                severity="warning",
            )
            continue
        if sid in result:
            errors.add(
                E_ALIGNMENT_ID_MISMATCH,
                f"对齐行编号 {sid} 重复，保留首次出现的记录",
                line_no=line_no,
                sid=sid,
                severity="warning",
            )
            continue
        edges: list[tuple[int, int]] = []
        bad_tokens: list[str] = []
        out_of_range: list[str] = []
        src_len, tgt_len = lengths[sid]
        for token in right.split():
            parts = token.split("-")
            if len(parts) != 2:
                bad_tokens.append(token)
                continue
            try:
                src_idx, tgt_idx = int(parts[0]), int(parts[1])
            except ValueError:
                bad_tokens.append(token)
                continue
            if not (0 <= src_idx < src_len and 0 <= tgt_idx < tgt_len):
                out_of_range.append(token)
                continue
            edges.append((src_idx, tgt_idx))
        if bad_tokens:
            errors.add(
                E_ALIGNMENT_BAD_FORMAT,
                f"句 {sid} 存在无法解析的对齐项 {bad_tokens}，已剔除",
                line_no=line_no,
                sid=sid,
                severity="warning",
            )
        if out_of_range:
            errors.add(
                E_ALIGNMENT_OUT_OF_RANGE,
                f"句 {sid} 存在越界对齐点 {out_of_range}（句长 {src_len}x{tgt_len}），已剔除",
                line_no=line_no,
                sid=sid,
                severity="warning",
            )
        result[sid] = Alignment(sid=sid, pairs=tuple(sorted(set(edges))), line_no=line_no)

    missing = sorted(valid_sids - set(result))
    for sid in missing:
        errors.add(
            E_ALIGNMENT_ID_MISMATCH,
            f"平行句 {sid} 缺少词对齐记录，抽取阶段将跳过该句",
            sid=sid,
            severity="warning",
        )
    return result


def read_mono(path: str, errors: ErrorCollector) -> list[tuple[str, ...]]:
    """读取目标单语语料；空内容行记录 E2001 并跳过。"""
    sentences: list[tuple[str, ...]] = []
    for line_no, raw in enumerate(_read_lines(path, errors), start=1):
        if not _is_content_line(raw):
            continue
        tokens = tuple(raw.split())
        if not tokens:
            errors.add(E_MONO_EMPTY_LINE, "单语语料出现空行，已跳过",
                       line_no=line_no, severity="warning")
            continue
        sentences.append(tokens)
    return sentences


def read_test(path: str, errors: ErrorCollector) -> list[tuple[str, ...]]:
    """读取测试源句；空句保留为 () 并由切分/解码模块记录失败原因。"""
    sentences: list[tuple[str, ...]] = []
    for line_no, raw in enumerate(_read_lines(path, errors), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            if not stripped:
                errors.add(
                    E_EMPTY_SENTENCE,
                    "测试句为空，解码阶段将给出失败原因",
                    line_no=line_no,
                    sid=len(sentences) + 1,
                    severity="warning",
                )
                sentences.append(())
            continue
        sentences.append(tuple(raw.split()))
    return sentences
