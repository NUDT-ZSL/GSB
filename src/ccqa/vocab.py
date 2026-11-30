"""受控词表：人工构造音频中可被解码的全部词语。

每个词对应一个稳定的整数 ID，合成时映射到特征频率，转写时再还原为中文。
数字 0-9 独立成词，转写阶段会把相邻数字合并为完整号码/数量。
"""

from __future__ import annotations

# 顺序即词 ID，请勿在已有词语中间插入，以免改变历史音频的编码
WORDS: list[str] = [
    # 0-9 数字
    "零", "一", "二", "三", "四", "五", "六", "七", "八", "九",
    # 通用/寒暄与动作（仅保留人工脚本与槽位/意图定义实际使用的词）
    "您好", "请问", "谢谢", "再见", "好的", "明白", "抱歉",
    "确认", "麻烦", "可以", "需要", "尽快", "请", "后",
    # 业务名词
    "客服", "热线", "工单", "服务", "账单", "宽带", "故障",
    "套餐", "流量", "话费", "地址", "时间", "费用", "维修",
    "升级", "预约", "回访", "联系电话", "编号",
    # 动作与状态
    "办理", "查询", "报修", "咨询", "解决", "安排", "上门",
    "重启", "更改", "登记", "核实", "提供", "收到", "无法",
    "已经", "明天", "上午", "下午", "号楼", "单元",
    # 场景补充词
    "什么", "上网", "建议", "先", "信号", "卡顿", "路由器",
]

WORD_TO_ID: dict[str, int] = {word: idx for idx, word in enumerate(WORDS)}
ID_TO_WORD: dict[int, str] = {idx: word for idx, word in enumerate(WORDS)}
DIGIT_IDS = set(range(10))

# 意图关键词（客服侧话术），与 data/intents.json 保持一致
INTENT_KEYWORDS: dict[str, list[str]] = {
    "故障报修": ["报修", "故障", "上门", "维修", "安排", "工单"],
    "账单查询": ["账单", "查询", "话费", "费用", "核实"],
    "套餐变更": ["套餐", "更改", "升级", "流量", "办理"],
    "退款申请": ["账单", "费用", "工单", "登记"],
    "投诉建议": ["回访", "抱歉", "确认", "解决"],
}


def word_id(word: str) -> int:
    if word not in WORD_TO_ID:
        raise KeyError(f"受控词表中不存在词语: {word}")
    return WORD_TO_ID[word]


def token_frequency(word_id_value: int, speaker_index: int) -> float:
    """返回某角色说出某词时使用的特征频率。

    speaker_index: 0=客服, 1=客户。两个角色的同词频率相差固定偏移，
    使解码端可以同时确定"说了什么词"和"是谁说的"。
    """
    from .config import FREQ_BASE, FREQ_STEP, SPEAKER_FREQ_SHIFT

    return (
        FREQ_BASE
        + word_id_value * FREQ_STEP
        + speaker_index * SPEAKER_FREQ_SHIFT
    )
