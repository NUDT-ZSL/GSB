"""批次探索选择：输入校验 + UCB 与层级覆盖缺口加权贪心。

选择规则（``strategy="ucb_gap"``，平台正式策略）
------------------------------------------------
对每个通过校验的材料 m，在批次开始时维护：

- ``pulls(m)``：该材料在本场景此前批次中的实际曝光次数（探索位与竞争位
  曝光都计入）；
- ``gap(n)``：材料所在层级 n 的覆盖缺口 =
  ``1 - (已曝光不同材料数 + 本批已选探索材料数) / 层级候选材料数``；
- UCB 值：``ucb(m) = score(m) + UCB_C / sqrt(1 + pulls(m))``
  （无点击/反馈历史时，用曝光计数构造上置信界奖金，新材料奖金最大）；
- 探索优先级：``priority(m) = ucb(m) + GAP_LAMBDA * gap(n)``。

每一步在“未充分曝光”（``pulls < SATURATION_PULLS``）且本批未选的材料中
取优先级最高者，消耗 1 个探索额度；贪心过程中本批已选材料会实时缩小对应
层级缺口，保证覆盖向未覆盖层级扩散。预算用尽或探索池耗尽即停止。

剩余展示位由全部本批未入选材料按初检分排序竞争（``score_competition``，
``amount=0``，不消耗探索预算）；已充分曝光材料因此只能走这条路径。

``strategy="score_only"`` 是对照基线（模拟“只看初检分”的旧投放）：
探索位直接按初检分取前 ``budget`` 个，不使用 UCB/缺口/饱和路由。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from . import codes
from .attribution import attribute_for_batch, node_belongs
from .codes import (
    BATCH_ACCEPTED as ACCEPTED,
    BATCH_REJECTED as REJECTED,
    ENVIRONMENT_OFFLINE,
    SLOT_EXPLORATION,
    SLOT_SCORE_COMPETE,
    BusinessCode,
)
from .scoring import UCB_C, GAP_LAMBDA, SATURATION_PULLS
from .taxonomy import NODES, TREE_ORDER, normalize_manual_label


def material_text(record: dict) -> str:
    """合并材料名称、牌号与供应商描述为抽取文本。"""
    parts = [
        record.get("name") or "",
        record.get("grade") or "",
        record.get("supplier_desc") or "",
    ]
    return " ".join(str(p) for p in parts if str(p).strip())


def make_exception(batch_no: str, seq: int, record: Optional[dict],
                   code: str, message: str,
                   unmatched: Optional[List[str]] = None) -> dict:
    raw_text = material_text(record) if record is not None else ""
    return {
        "batch_no": batch_no,
        "seq": seq,
        "material_id": record.get("material_id") if record is not None else None,
        "business_code": code,
        "message": codes.CODE_MESSAGES_ZH.get(code, message),
        "raw_text": raw_text[:500],
        "unmatched_terms": list(unmatched or []),
    }


def validate_record(record: dict, extraction: dict, batch_no: str,
                    seq: int) -> Tuple[Optional[dict], Optional[dict]]:
    """校验单条材料输入。

    返回 ``(candidate, exception)``；二者恰有一个非空（校验通过时
    exception 为 None）。任何异常都被转成业务码异常记录，绝不向上抛出。
    """
    try:
        raw_id = record.get("material_id")
        mid = str(raw_id).strip() if raw_id is not None else ""
        text = material_text(record)

        if not mid:
            return None, make_exception(
                batch_no, seq, record, BusinessCode.MISSING_ID,
                "材料缺少 material_id")
        if not text.strip():
            return None, make_exception(
                batch_no, seq, record, BusinessCode.EMPTY_TEXT,
                "材料文本为空")

        manual_raw = record.get("manual_label")
        manual_node: Optional[str] = None
        if manual_raw is not None and str(manual_raw).strip():
            manual_node = normalize_manual_label(manual_raw)
            if manual_node is None:
                return None, make_exception(
                    batch_no, seq, record, BusinessCode.LABEL_INVALID,
                    f"人工层级标签无法归一: {manual_raw}")

        if not extraction.get("normalized"):
            return None, make_exception(
                batch_no, seq, record, BusinessCode.HIERARCHY_MISSING,
                "文本纤维种类无法归一到标签树且无有效人工标签",
                unmatched=extraction.get("unmatched_terms"))

        leaf_node = extraction.get("leaf_node_id")
        top_node = extraction.get("top_node_id")
        resolved_node = leaf_node or top_node

        if leaf_node is None and not extraction.get("grade_resolved"):
            # 文本只归一到大类，牌号也无法归一到家族；若有人工细类标签可补救
            if manual_node is not None and NODES[manual_node].level == 2:
                resolved_node = manual_node
            else:
                return None, make_exception(
                    batch_no, seq, record, BusinessCode.GRADE_UNRESOLVED,
                    "牌号代号无法归一到内置牌号家族目录",
                    unmatched=extraction.get("unmatched_terms"))

        if resolved_node is None or resolved_node not in NODES:
            return None, make_exception(
                batch_no, seq, record, BusinessCode.HIERARCHY_MISSING,
                "层级解析结果为空")

        candidate = {
            "material_id": mid,
            "record": record,
            "extraction": extraction,
            "node_id": resolved_node,
            "family_id": extraction.get("family_id"),
            "manual_node": manual_node,
            "score": None,
        }
        return candidate, None
    except Exception as exc:  # 防御性：单材料异常不得中断整批
        return None, make_exception(
            batch_no, seq, record, BusinessCode.HIERARCHY_MISSING,
            f"材料校验发生未预期异常: {type(exc).__name__}: {exc}")


@dataclass
class ScenarioState:
    """跨批次累积状态（每个场景独立从空状态开始）。"""
    pulls: Dict[str, int] = field(default_factory=dict)
    exposed_materials: set = field(default_factory=set)
    material_node: Dict[str, str] = field(default_factory=dict)
    node_members: Dict[str, set] = field(default_factory=lambda: {nid: set() for nid in TREE_ORDER})
    node_streak: Dict[str, int] = field(default_factory=lambda: {nid: 0 for nid in TREE_ORDER})
    history_batches: List[dict] = field(default_factory=list)

    def exposure_count(self, material_id: str) -> int:
        return self.pulls.get(material_id, 0)


def _candidate_counts(candidates: Sequence[dict]) -> Dict[str, int]:
    counts = {nid: 0 for nid in TREE_ORDER}
    for cand in candidates:
        for nid in TREE_ORDER:
            if node_belongs(cand["node_id"], nid):
                counts[nid] += 1
    return counts


def _coverage_rows(batch_no: str, batch_seq: int, state: ScenarioState,
                   candidates: Sequence[dict],
                   item_node_counts: Dict[str, int]) -> List[dict]:
    candidate_counts = _candidate_counts(candidates)
    rows: List[dict] = []
    for nid in TREE_ORDER:
        node = NODES[nid]
        batch_count = _count_items_in_node(item_node_counts, nid)
        if batch_count > 0:
            state.node_streak[nid] = 0
        else:
            state.node_streak[nid] = state.node_streak.get(nid, 0) + 1

        exposed_distinct = sum(
            1 for mid in state.exposed_materials
            if node_belongs(state.material_node.get(mid), nid)
        )
        candidate_total = candidate_counts[nid]
        coverage_rate = (exposed_distinct / candidate_total) if candidate_total else 0.0
        rows.append({
            "batch_no": batch_no,
            "batch_seq": batch_seq,
            "node_id": nid,
            "node_name_zh": node.name_zh,
            "node_level": node.level,
            "candidate_count": candidate_total,
            "exposed_distinct": exposed_distinct,
            "batch_exposure_count": batch_count,
            "coverage_rate": round(coverage_rate, 6),
            "uncovered_streak": state.node_streak[nid],
        })
    return rows


def _count_items_in_node(item_node_counts: Dict[str, int], node_id: str) -> int:
    total = 0
    for member_node, count in item_node_counts.items():
        if node_belongs(member_node, node_id):
            total += count
    return total


def _explore_greedy(candidates: Sequence[dict], score_by_id: Dict[str, float],
                    state: ScenarioState, budget: int, display_slots: int,
                    strategy: str, batch_no: str) -> Tuple[List[dict], List[dict]]:
    """返回 (探索入选条目 dict 列表, 起始优先级排名)。"""
    cap = max(0, min(int(budget), int(display_slots)))
    eligible = [
        c for c in candidates
        if c["material_id"] in score_by_id
        and (strategy == "score_only"
             or state.exposure_count(c["material_id"]) < SATURATION_PULLS)
    ]

    ranking_start: List[dict] = []
    for cand in eligible:
        mid = cand["material_id"]
        score = score_by_id[mid]
        pulls = state.exposure_count(mid)
        ucb = score + UCB_C / math.sqrt(1 + pulls)
        node_id = cand["node_id"]
        node_total = sum(1 for c in candidates if c["node_id"] == node_id) or 1
        gap = 1.0 - len(state.node_members.get(node_id, set())) / node_total
        priority = ucb + GAP_LAMBDA * gap if strategy == "ucb_gap" else score
        ranking_start.append({
            "material_id": mid,
            "node_id": node_id,
            "initial_score": round(score, 6),
            "ucb_value": round(ucb, 6),
            "gap_at_start": round(max(0.0, gap), 6),
            "priority_start": round(priority, 6),
            "pulls_before_batch": pulls,
        })
    ranking_start.sort(key=lambda r: (-r["priority_start"], -r["initial_score"],
                                      r["material_id"]))
    for rank, row in enumerate(ranking_start, start=1):
        row["start_rank"] = rank

    picked: List[dict] = []
    picked_ids: set = set()
    in_batch_node_picks: Dict[str, int] = {}
    pool = list(eligible)

    while len(picked) < cap and pool:
        best_cand: Optional[dict] = None
        best_key: Optional[tuple] = None
        for cand in pool:
            mid = cand["material_id"]
            score = score_by_id[mid]
            pulls = state.exposure_count(mid)
            ucb = score + UCB_C / math.sqrt(1 + pulls)
            node_id = cand["node_id"]
            node_total = sum(1 for c in candidates if c["node_id"] == node_id) or 1
            exposed_now = len(state.node_members.get(node_id, set())) + \
                in_batch_node_picks.get(node_id, 0)
            gap = max(0.0, 1.0 - exposed_now / node_total)
            if strategy == "ucb_gap":
                priority = ucb + GAP_LAMBDA * gap
            else:
                priority = score
            # 确定性裁决：优先级 -> 初检分 -> material_id 升序
            key = (priority, score)
            if best_key is None or key > best_key or (
                    key == best_key and mid < best_cand["material_id"]):
                best_key = key
                best_cand = cand
        assert best_cand is not None
        pool.remove(best_cand)
        picked_ids.add(best_cand["material_id"])
        node_id = best_cand["node_id"]
        in_batch_node_picks[node_id] = in_batch_node_picks.get(node_id, 0) + 1

        mid = best_cand["material_id"]
        score = score_by_id[mid]
        pulls = state.exposure_count(mid)
        ucb = score + UCB_C / math.sqrt(1 + pulls)
        node_total = sum(1 for c in candidates if c["node_id"] == node_id) or 1
        exposed_now = len(state.node_members.get(node_id, set())) + \
            in_batch_node_picks[node_id]
        gap_at_pick = max(0.0, 1.0 - exposed_now / node_total)
        priority = (ucb + GAP_LAMBDA * gap_at_pick) if strategy == "ucb_gap" else score
        picked.append({
            "material_id": mid,
            "material_name": best_cand["record"].get("name", ""),
            "node_id": node_id,
            "node_name_zh": NODES[node_id].name_zh,
            "is_exploration": True,
            "slot_kind": SLOT_EXPLORATION,
            "environment": ENVIRONMENT_OFFLINE,
            "amount": 1.0,
            "explore_cost": 1.0,
            "initial_score": round(score, 6),
            "ucb_value": round(ucb, 6),
            "gap_at_pick": round(gap_at_pick, 6),
            "priority": round(priority, 6),
            "pick_order": len(picked) + 1,
        })
    return picked, ranking_start


def _exploit_fill(candidates: Sequence[dict], score_by_id: Dict[str, float],
                  chosen_ids: set, slots: int) -> List[dict]:
    """剩余展示位按初检分竞争（不消耗探索预算）。"""
    pool = [c for c in candidates
            if c["material_id"] not in chosen_ids
            and c["material_id"] in score_by_id]
    pool.sort(key=lambda c: (-score_by_id[c["material_id"]], c["material_id"]))
    items: List[dict] = []
    for cand in pool[:max(0, slots)]:
        mid = cand["material_id"]
        score = score_by_id[mid]
        items.append({
            "material_id": mid,
            "material_name": cand["record"].get("name", ""),
            "node_id": cand["node_id"],
            "node_name_zh": NODES[cand["node_id"]].name_zh,
            "is_exploration": False,
            "slot_kind": SLOT_SCORE_COMPETE,
            "environment": ENVIRONMENT_OFFLINE,
            "amount": 0.0,
            "explore_cost": 0.0,
            "initial_score": round(score, 6),
            "ucb_value": None,
            "gap_at_pick": None,
            "priority": round(score, 6),
            "pick_order": None,
        })
    return items


def run_batch(batch_cfg: dict, scenario_id: str, batch_seq: int,
              pool_records: Sequence[dict], score_by_id: Dict[str, float],
              state: ScenarioState, query_id: Optional[str] = None,
              strategy: str = "ucb_gap") -> dict:
    """执行单个批次：校验 -> 选择 -> 状态更新 -> 覆盖快照 -> 归因。"""
    batch_no = batch_cfg["batch_no"]
    budget = batch_cfg.get("budget", 0)
    display_slots = int(batch_cfg.get("display_slots", 0))

    base = {
        "batch_no": batch_no,
        "scenario_id": scenario_id,
        "batch_seq": batch_seq,
        "query_id": query_id or batch_cfg.get("query_id"),
        "environment": ENVIRONMENT_OFFLINE,
        "strategy": strategy,
        "budget_total": budget,
        "display_slots": display_slots,
    }

    # ---- 批次级预算闸门（零/负预算按业务码拒绝并写入账目） ----
    if not isinstance(budget, (int, float)) or isinstance(budget, bool):
        return _rejected_batch(base, state, BusinessCode.BUDGET_ZERO,
                               "预算额度不是数值")
    if budget < 0:
        return _rejected_batch(base, state, BusinessCode.BUDGET_NEGATIVE,
                               f"探索预算为负值: {budget}")
    if budget == 0:
        return _rejected_batch(base, state, BusinessCode.BUDGET_ZERO,
                               "探索预算为 0")

    # ---- 逐材料校验（单材料异常不中断） ----
    candidates: List[dict] = []
    exceptions: List[dict] = []
    for seq, record in enumerate(pool_records, start=1):
        ext = record.get("_extraction")
        if ext is None:
            # 允许直接传入带抽取结果的记录；否则现场抽取
            from .taxonomy import extract_material
            text = material_text(record)
            ext = extract_material(record.get("material_id") or f"__seq_{seq}",
                                   text).to_dict()
            record = dict(record)
            record["_extraction"] = ext
        candidate, exception = validate_record(record, ext, batch_no, seq)
        if exception is not None:
            exceptions.append(exception)
        elif candidate is not None:
            candidate["score"] = score_by_id.get(candidate["material_id"])
            if candidate["score"] is None:
                exceptions.append(make_exception(
                    batch_no, seq, record, BusinessCode.HIERARCHY_MISSING,
                    "材料缺少构造向量或初检分，无法参与选择"))
            else:
                candidates.append(candidate)

    # ---- 探索选择 ----
    explore_items, ranking_start = _explore_greedy(
        candidates, score_by_id, state, int(budget), display_slots, strategy, batch_no)
    chosen_ids = {item["material_id"] for item in explore_items}
    exploit_items = _exploit_fill(
        candidates, score_by_id, chosen_ids,
        max(0, display_slots - len(explore_items)))

    items = explore_items + exploit_items
    for seq, item in enumerate(items, start=1):
        item["seq"] = seq

    consumed = float(sum(item["amount"] for item in explore_items))
    remaining = float(budget) - consumed

    # ---- 状态累积（实际曝光即计数，探索/竞争位都计入） ----
    item_node_counts: Dict[str, int] = {}
    for item in items:
        mid = item["material_id"]
        node_id = item["node_id"]
        state.pulls[mid] = state.pulls.get(mid, 0) + 1
        state.exposed_materials.add(mid)
        state.material_node[mid] = node_id
        state.node_members.setdefault(node_id, set()).add(mid)
        item_node_counts[node_id] = item_node_counts.get(node_id, 0) + 1

    coverage_rows = _coverage_rows(
        batch_no, batch_seq, state, candidates, item_node_counts)

    result = {
        **base,
        "status": ACCEPTED,
        "reject_code": None,
        "budget_consumed": round(consumed, 6),
        "budget_remaining": round(remaining, 6),
        "exploration_count": len(explore_items),
        "exploitation_count": len(exploit_items),
        "item_count": len(items),
        "candidate_count": len(candidates),
        "exception_count": len(exceptions),
        "items": items,
        "exceptions": exceptions,
        "coverage": coverage_rows,
        "exploration_ranking_start": ranking_start,
    }
    state.history_batches.append(result)

    # ---- 归因（基于本批之后的覆盖状态与历史窗口） ----
    result["attribution"] = attribute_for_batch(
        result, coverage_rows, candidates, score_by_id, state.history_batches)
    return result


def _rejected_batch(base: dict, state: ScenarioState, code: str,
                    message: str) -> dict:
    exception = make_exception(base["batch_no"], 0, None, code, message)
    result = {
        **base,
        "status": REJECTED,
        "reject_code": code,
        "budget_consumed": 0.0,
        "budget_remaining": float(base["budget_total"]),
        "exploration_count": 0,
        "exploitation_count": 0,
        "item_count": 0,
        "candidate_count": 0,
        "exception_count": 1,
        "items": [],
        "exceptions": [exception],
        "coverage": [],
        "exploration_ranking_start": [],
        "attribution": [],
    }
    # 被拒绝批次不推进覆盖状态、不进入归因窗口
    return result
