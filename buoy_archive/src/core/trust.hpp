#pragma once

#include "format.hpp"

namespace ba {

// 成员级处理事件：内核解析结果与生成器真值标注统一使用该结构
struct MemberEvent {
    u32 uid = 0;
    u32 buoyId = 0;
    u32 slotId = 0;
    i64 timestampSec = 0;
    i64 slotStartSec = 0;
    i64 slotEndSec = 0;
    i32 waveHeightMm = 0;
    i32 windSpeedDmps = 0;
    bool hasFields = false;
    std::string status;          // ST_OK / ST_RETRANS_DICT / ST_REJECTED
    std::string category;        // 拒收类别（status=rejected 时）
    bool hardCorrupt = false;
    bool hasLocalOverride = false;
    u32 refCount = 0;
    u32 oobCount = 0;
    std::vector<RefHit> refs;
    std::vector<RefHit> violations;
};

MemberEvent makeEventFromParsed(const DirEntry& dir, const SlotInfo* slot,
                                const ParsedMember& pm);

// events.csv 交换格式（切分投喂合并后由 aggregate 子命令重算视图）
std::string encodeRefsDetail(const std::vector<RefHit>& refs);
std::vector<RefHit> decodeRefsDetail(const std::string& detail, u32 uid);
void writeEventsCsv(const std::vector<MemberEvent>& events, const std::string& path);
std::vector<MemberEvent> loadEventsCsv(const std::string& path);

struct SlotView {
    u32 slotId = 0;
    i64 startTs = 0;
    i64 endTs = 0;
    u32 total = 0;
    u32 credible = 0;
    u32 refRetransmit = 0;
    u32 hardRejected = 0;
    double weight = 0.0;
    std::string status; // usable | degraded | missing
};

struct IntervalView {
    u32 intervalId = 0;
    u32 startSlotId = 0;
    i64 startTs = 0;
    u32 endSlotId = 0;
    i64 endTs = 0;
    u32 slotCount = 0;
    double weightMin = 0.0;
    double weightMean = 0.0;
};

struct ActionView {
    u32 slotId = 0;
    i64 startTs = 0;
    i64 endTs = 0;
    std::string action;     // retransmit | mark_missing
    std::string reasons;
    std::string memberUids;
    u32 nonCredible = 0;
};

struct RunView {
    u32 runId = 0;
    u32 startUid = 0;
    u32 endUid = 0;
    u32 runLength = 0;
    std::string categories;
    u32 recoveryUid = 0;
    bool hasRecovery = false;
    u32 recoverySlotId = 0;
    i64 recoveryStartTs = 0;
};

std::vector<SlotView> buildSlotViews(const std::vector<MemberEvent>& events);
std::vector<IntervalView> buildIntervals(const std::vector<SlotView>& slots);
std::vector<ActionView> buildActions(const std::vector<MemberEvent>& events,
                                     const std::vector<SlotView>& slots);
std::vector<RunView> buildRecoveryRuns(const std::vector<MemberEvent>& events);

std::string formatWeight(double w);

// 写出内核持久账目视图。heavy=true（默认）写出全部 CSV + JSONL + events.csv；
// heavy=false 为 200MB 级基准轮的轻量模式：只写结论性视图与越界证据，
// 不写全量引用审计/JSONL/事件交换文件，避免内存与磁盘随引用总量膨胀。
void writeViews(const std::vector<MemberEvent>& events, const std::string& outDir,
                bool heavy = true);

// 供生成器写真值账目（与内核视图同构、同列、同排序）
void writeTruthAccounts(const std::vector<MemberEvent>& events,
                        const std::vector<SlotView>& slots,
                        const std::vector<IntervalView>& intervals,
                        const std::vector<ActionView>& actions,
                        const std::vector<RunView>& runs,
                        const std::string& dir);

} // namespace ba
