"""命令行检索报告组装：候选枚举明细、代价明细、裁决依据、差异清单。"""

from . import cost as cost_model
from .schema import CANDIDATE_INDEXES

LINE = "=" * 72
SUB = "-" * 72


def _fmt_pred(item):
    if item[1] == "eq":
        return "%s = %r" % (item[0], item[2])
    return "%s in [%r, %r]" % (item[0], item[2], item[3])


def _fmt_key_sequence(seq):
    if not seq:
        return "(空)"
    parts = []
    for item in seq:
        if item[1] == "eq":
            parts.append("%s = %r" % (item[0], item[2]))
        else:
            parts.append("%s in [%r, %r]" % (item[0], item[2], item[3]))
    return " AND ".join(parts)


def render_header(stats, n_rows):
    lines = [
        LINE,
        "会议消息与字幕检索内核 - 命令行检索报告",
        LINE,
        "样本规模: 频道 %d，参会者 %d，消息 %d，字幕片段 %d"
        % (stats["channels"], stats["participants"], stats["messages"],
           stats["captions"]),
        "消息表当前实际行数: %d（代价计算实时取自本行数与现查分布，"
        "不依赖任何运行期累积的统计摘要）" % n_rows,
        "",
        "候选复合索引清单:",
    ]
    for name, cols in CANDIDATE_INDEXES:
        lines.append("  %s(%s)" % (name, ", ".join(cols)))
    lines.append("")
    lines.append("代价模型常量（可复算）:")
    lines.append("  每表页行数 ROWS_PER_PAGE = %d" % cost_model.ROWS_PER_PAGE)
    lines.append("  索引叶页条目数 INDEX_ENTRIES_PER_PAGE = %d"
                 % cost_model.INDEX_ENTRIES_PER_PAGE)
    lines.append("  页访问折合键比较 PAGE_WEIGHT = %d" % cost_model.PAGE_WEIGHT)
    lines.append("  全表扫描: 比较 = 行数；页 = ceil(行数 / ROWS_PER_PAGE)")
    lines.append("  索引扫描: 比较 = ceil(log2(行数)) + 前缀命中行数 + 回表残余谓词求值数；")
    lines.append("            页 = ceil(前缀命中行数 / INDEX_ENTRIES_PER_PAGE) + 前缀命中行数")
    lines.append("  总代价 = 比较次数 + 页访问数 * PAGE_WEIGHT；裁决取较小者，平手回全表")
    return lines


def render_query(result):
    lines = [SUB, "%s  %s" % (result["id"], result["desc"]), SUB]
    if result["rejected"]:
        lines.append("业务拒绝: %s" % result["reject_reason"])
        lines.append("该检索未写入任何命中结果，其余检索继续执行。")
        return lines

    lines.append("合取分支展开（DNF）与按键归并:")
    for detail in result["enumeration"]:
        if not detail["satisfiable"]:
            lines.append("  分支 %d: 谓词矛盾（等值冲突或区间交集为空），"
                         "该分支恒空" % detail["branch"])
            continue
        lines.append("  分支 %d 索引键序列: %s"
                     % (detail["branch"],
                        _fmt_key_sequence(detail["key_sequence"])))

    lines.append("候选索引枚举行:")
    for detail in result["enumeration"]:
        if not detail["satisfiable"]:
            continue
        for cand in detail["usable"]:
            prefix = ", ".join(_fmt_pred(p) for p in cand["covered_prefix"])
            residual = ", ".join(cand["residual_columns"]) or "无"
            lines.append(
                "  分支 %d 命中 %s: 覆盖前缀 [%s]；回表取值列: %s"
                % (detail["branch"], cand["index"], prefix, residual)
            )
        for cand in detail["unusable"]:
            lines.append(
                "  分支 %d 跳过 %s: 前缀为空（%s）"
                % (detail["branch"], cand["index"], cand["missing_prefix"])
            )

    decision = result["decision"]
    lines.append("代价明细（实时现算）:")
    full = decision["full_cost"]
    lines.append("  全表扫描: 比较 %d，页 %d，总代价 %d"
                 % (full["comparisons"], full["pages"], full["total"]))
    if decision["index_cost"] is None:
        lines.append("  索引扫描: 不可行（至少一个分支无可用候选索引）")
    else:
        idx = decision["index_cost"]
        lines.append("  索引扫描: 比较 %d，页 %d，总代价 %d"
                     % (idx["comparisons"], idx["pages"], idx["total"]))
        for item in decision["per_branch"]:
            if not item.get("satisfiable"):
                lines.append("    分支 %d: %s" % (item["branch"], item["note"]))
                continue
            lines.append(
                "    分支 %d 选 %s: 前缀命中 %d 行，定位比较 %d，"
                "残余求值 %d，索引页 %d，回表页 %d，小计 %d"
                % (item["branch"], item["index"], item["matched_rows"],
                   item["seek_comparisons"], item["residual_evals"],
                   item["index_pages"], item["table_pages"], item["total"])
            )
    lines.append("访问路径裁决: %s" % decision["path"])
    lines.append("裁决依据: %s" % decision["reason"])

    hits = result["hits"]
    caption_count = sum(len(m["captions"]) for m in hits)
    lines.append("执行结果: 命中消息 %d 条，关联字幕片段 %d 条"
                 % (len(hits), caption_count))
    lines.append("排序: logical_time 升序，并列按 message_id 升序（稳定）")
    preview = hits[:5]
    for pos, msg in enumerate(preview):
        lines.append(
            "  [%d] message_id=%d logical_time=%d channel=%d speaker=%d "
            "keyword=%s captions=%d"
            % (pos, msg["message_id"], msg["logical_time"], msg["channel_id"],
               msg["speaker_id"], msg["keyword"], len(msg["captions"]))
        )
    if len(hits) > len(preview):
        lines.append("  ... 其余 %d 条略" % (len(hits) - len(preview)))
    lines.append("重复执行一致性: %s"
                 % ("通过（两次执行结果逐条一致）" if result["repeat_identical"]
                    else "不通过"))
    if result["diffs"]:
        lines.append("基准比对差异清单:")
        for diff in result["diffs"]:
            lines.append("  %s" % diff)
    else:
        lines.append("基准比对: 与独立全表扫描基准逐条一致（集合与顺序均无差异）")
    return lines


def render_summary(results):
    lines = [LINE, "汇总", LINE]
    rejected = [r for r in results if r["rejected"]]
    fallbacks = [r for r in results
                 if not r["rejected"] and r["decision"]["fallback"]]
    cost_full = [r for r in results
                 if not r["rejected"] and not r["decision"]["fallback"]
                 and r["decision"]["path"] == "full_scan"]
    index_path = [r for r in results
                  if not r["rejected"] and r["decision"]["path"] == "index_scan"]
    bad = [r for r in results if not r["rejected"] and r["diffs"]]
    unstable = [r for r in results
                if not r["rejected"] and not r["repeat_identical"]]

    lines.append("索引扫描路径: %s"
                 % (", ".join(r["id"] for r in index_path) or "无"))
    lines.append("代价裁决回全表: %s"
                 % (", ".join(r["id"] for r in cost_full) or "无"))
    lines.append("无候选索引退回全表清单（含退回理由）:")
    if fallbacks:
        for r in fallbacks:
            missing = sorted({
                u["index"] for d in r["enumeration"] if d["satisfiable"]
                for u in d["unusable"]
            })
            pred_cols = sorted({
                item[0] for d in r["enumeration"] if d["satisfiable"]
                for item in d["key_sequence"]
            })
            first_cols = {cols[0] for _, cols in CANDIDATE_INDEXES}
            lacking = [c for c in pred_cols if c not in first_cols]
            if lacking:
                shape = "、".join("以 %s 为首列的复合索引" % c for c in lacking)
            else:
                shape = "无（首列均存在，但分支内组合未形成可用前缀）"
            lines.append("  %s: %s；缺失前缀形态涉及 %s"
                         % (r["id"], r["decision"]["reason"],
                            ", ".join(missing)))
            lines.append("      缺失的索引前缀形态: %s" % shape)
    else:
        lines.append("  无")
    lines.append("业务拒绝清单:")
    if rejected:
        for r in rejected:
            lines.append("  %s: %s" % (r["id"], r["reject_reason"]))
    else:
        lines.append("  无")
    if bad:
        lines.append("基准比对差异: "
                     + "；".join("%s 有 %d 项" % (r["id"], len(r["diffs"]))
                                 for r in bad))
    else:
        lines.append("基准比对差异: 全部检索零差异")
    if unstable:
        lines.append("重复执行一致性: %s 不通过"
                     % "；".join(r["id"] for r in unstable))
    else:
        lines.append("重复执行一致性: 全部通过")
    ok = not bad and not unstable
    if ok:
        lines.append("验收结论: 通过——命中集合与排序顺序同全表扫描基准逐条吻合")
    else:
        lines.append("验收结论: 未通过，见差异清单")
    return lines
