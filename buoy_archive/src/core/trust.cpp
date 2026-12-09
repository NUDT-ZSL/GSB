#include "trust.hpp"

#include <cmath>
#include <map>

namespace ba {

std::string formatWeight(double w) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%.4f", w);
    return buf;
}

MemberEvent makeEventFromParsed(const DirEntry& dir, const SlotInfo* slot,
                                const ParsedMember& pm) {
    MemberEvent e;
    e.uid = dir.uid;
    e.buoyId = dir.buoyId;
    e.slotId = dir.slotId;
    if (slot) {
        e.slotStartSec = slot->startSec;
        e.slotEndSec = slot->endSec;
        e.timestampSec = slot->startSec;
    }
    e.hasLocalOverride = pm.hasLocalOverride;
    e.refs = pm.allRefs;
    e.violations = pm.violations;
    e.refCount = pm.totalRefs;
    e.oobCount = static_cast<u32>(e.violations.size());
    if (!pm.category.empty()) {
        e.status = ST_REJECTED;
        e.category = pm.category;
        e.hardCorrupt = true;
        e.hasFields = false;
    } else if (!pm.violations.empty()) {
        e.status = ST_RETRANS_DICT;
        e.category = CAT_DICT_OOB;
        e.hardCorrupt = false;
        e.hasFields = pm.core.valid;
        if (pm.core.valid) {
            e.buoyId = pm.core.buoyId;
            e.timestampSec = pm.core.timestampSec;
            e.waveHeightMm = pm.core.waveHeightMm;
            e.windSpeedDmps = pm.core.windSpeedDmps;
        }
    } else {
        e.status = ST_OK;
        e.hardCorrupt = false;
        e.hasFields = pm.core.valid;
        if (pm.core.valid) {
            e.buoyId = pm.core.buoyId;
            e.timestampSec = pm.core.timestampSec;
            e.waveHeightMm = pm.core.waveHeightMm;
            e.windSpeedDmps = pm.core.windSpeedDmps;
        }
    }
    return e;
}

// ---------------- refs detail 编码 ----------------

static char resChar(const std::string& r) {
    if (r == "local") return 'L';
    if (r == "oob") return 'X';
    return 'S';
}
static std::string resFromChar(char c) {
    if (c == 'L') return "local";
    if (c == 'X') return "oob";
    return "shared";
}

std::string encodeRefsDetail(const std::vector<RefHit>& refs) {
    std::string out;
    for (const RefHit& h : refs) {
        char buf[160];
        std::snprintf(buf, sizeof(buf), "B%u@O%u#C%u/R%u:S%u:%c:A%llu;",
                      h.blockIndex, h.blockOffset, h.chainPos, h.refSeq, h.dictSlot,
                      resChar(h.resolution), static_cast<unsigned long long>(h.absOffset));
        out += buf;
    }
    if (!out.empty()) out.pop_back(); // 去掉末尾 ';'
    return out;
}

std::vector<RefHit> decodeRefsDetail(const std::string& detail, u32 uid) {
    std::vector<RefHit> refs;
    if (detail.empty()) return refs;
    std::size_t start = 0;
    while (start < detail.size()) {
        std::size_t semi = detail.find(';', start);
        std::string item = detail.substr(start, semi == std::string::npos ? std::string::npos : semi - start);
        if (!item.empty()) {
            RefHit h;
            h.uid = uid;
            char rc = 'S';
            unsigned long long absOff = 0;
            int bi = 0, bo = 0, cp = 0, rs = 0, slot = 0;
            std::sscanf(item.c_str(), "B%d@O%d#C%d/R%d:S%d:%c:A%llu",
                        &bi, &bo, &cp, &rs, &slot, &rc, &absOff);
            h.blockIndex = static_cast<u32>(bi);
            h.blockOffset = static_cast<u32>(bo);
            h.chainPos = static_cast<u32>(cp);
            h.refSeq = static_cast<u32>(rs);
            h.dictSlot = static_cast<u32>(slot);
            h.resolution = resFromChar(rc);
            h.absOffset = static_cast<u64>(absOff);
            refs.push_back(h);
        }
        if (semi == std::string::npos) break;
        start = semi + 1;
    }
    return refs;
}

void writeEventsCsv(const std::vector<MemberEvent>& events, const std::string& path) {
    std::string s;
    s += "uid,buoy_id,slot_id,timestamp_sec,slot_start_sec,slot_end_sec,"
         "wave_height_mm,wind_speed_dmps,has_fields,status,category,hard_corrupt,"
         "has_local_override,ref_count,oob_count,refs_detail\n";
    for (const MemberEvent& e : events) {
        std::string row;
        row.reserve(160 + e.refs.size() * 48);
        row += std::to_string(e.uid); row += ',';
        row += std::to_string(e.buoyId); row += ',';
        row += std::to_string(e.slotId); row += ',';
        row += std::to_string(e.timestampSec); row += ',';
        row += std::to_string(e.slotStartSec); row += ',';
        row += std::to_string(e.slotEndSec); row += ',';
        row += std::to_string(e.waveHeightMm); row += ',';
        row += std::to_string(e.windSpeedDmps); row += ',';
        row += e.hasFields ? "1," : "0,";
        row += e.status; row += ',';
        row += e.category; row += ',';
        row += e.hardCorrupt ? "1," : "0,";
        row += e.hasLocalOverride ? "1," : "0,";
        row += std::to_string(e.refCount); row += ',';
        row += std::to_string(e.oobCount); row += ',';
        row += encodeRefsDetail(e.refs);
        row += '\n';
        s += row;
    }
    writeFileText(path, s);
}

std::vector<MemberEvent> loadEventsCsv(const std::string& path) {
    CsvTable t = CsvTable::load(path);
    std::vector<MemberEvent> evs;
    evs.reserve(t.rows.size());
    for (const auto& r : t.rows) {
        MemberEvent e;
        auto u32f = [&](const char* name) -> u32 {
            const std::string& v = t.get(r, name, "0");
            return static_cast<u32>(std::stoul(v));
        };
        auto i64f = [&](const char* name) -> i64 {
            return static_cast<i64>(std::stoll(t.get(r, name, "0")));
        };
        e.uid = u32f("uid");
        e.buoyId = u32f("buoy_id");
        e.slotId = u32f("slot_id");
        e.timestampSec = i64f("timestamp_sec");
        e.slotStartSec = i64f("slot_start_sec");
        e.slotEndSec = i64f("slot_end_sec");
        e.waveHeightMm = static_cast<i32>(std::stoi(t.get(r, "wave_height_mm", "0")));
        e.windSpeedDmps = static_cast<i32>(std::stoi(t.get(r, "wind_speed_dmps", "0")));
        e.hasFields = t.get(r, "has_fields", "0") == "1";
        e.status = t.get(r, "status");
        e.category = t.get(r, "category");
        e.hardCorrupt = t.get(r, "hard_corrupt", "0") == "1";
        e.hasLocalOverride = t.get(r, "has_local_override", "0") == "1";
        e.refCount = u32f("ref_count");
        e.oobCount = u32f("oob_count");
        e.refs = decodeRefsDetail(t.get(r, "refs_detail"), e.uid);
        for (const RefHit& h : e.refs) if (h.resolution == "oob") e.violations.push_back(h);
        evs.push_back(std::move(e));
    }
    return evs;
}

// ---------------- 聚合视图 ----------------

std::vector<SlotView> buildSlotViews(const std::vector<MemberEvent>& events) {
    std::map<u32, SlotView> bySlot;
    for (const MemberEvent& e : events) {
        SlotView& sv = bySlot[e.slotId];
        sv.slotId = e.slotId;
        sv.startTs = e.slotStartSec;
        sv.endTs = e.slotEndSec;
        ++sv.total;
        if (e.status == ST_OK) ++sv.credible;
        else if (e.status == ST_RETRANS_DICT) ++sv.refRetransmit;
        else if (e.status == ST_REJECTED) ++sv.hardRejected;
    }
    std::vector<SlotView> out;
    out.reserve(bySlot.size());
    for (auto& kv : bySlot) {
        SlotView& sv = kv.second;
        sv.weight = sv.total ? static_cast<double>(sv.credible) / sv.total : 0.0;
        if (sv.weight >= SLOT_USABLE_WEIGHT) sv.status = "usable";
        else if (sv.weight > 0.0) sv.status = "degraded";
        else sv.status = "missing";
        out.push_back(sv);
    }
    return out;
}

std::vector<IntervalView> buildIntervals(const std::vector<SlotView>& slots) {
    std::vector<IntervalView> out;
    std::size_t i = 0;
    u32 id = 1;
    while (i < slots.size()) {
        if (slots[i].status != "usable") { ++i; continue; }
        std::size_t j = i;
        double wmin = slots[i].weight, wsum = slots[i].weight;
        while (j + 1 < slots.size() && slots[j + 1].status == "usable" &&
               slots[j + 1].slotId == slots[j].slotId + 1) {
            ++j;
            wmin = std::min(wmin, slots[j].weight);
            wsum += slots[j].weight;
        }
        IntervalView iv;
        iv.intervalId = id++;
        iv.startSlotId = slots[i].slotId;
        iv.startTs = slots[i].startTs;
        iv.endSlotId = slots[j].slotId;
        iv.endTs = slots[j].endTs;
        iv.slotCount = static_cast<u32>(j - i + 1);
        iv.weightMin = wmin;
        iv.weightMean = wsum / iv.slotCount;
        out.push_back(iv);
        i = j + 1;
    }
    return out;
}

std::vector<ActionView> buildActions(const std::vector<MemberEvent>& events,
                                     const std::vector<SlotView>& slots) {
    std::map<u32, std::vector<const MemberEvent*>> bySlot;
    for (const MemberEvent& e : events) bySlot[e.slotId].push_back(&e);
    std::vector<ActionView> out;
    for (const SlotView& sv : slots) {
        auto it = bySlot.find(sv.slotId);
        if (it == bySlot.end()) continue;
        std::vector<const MemberEvent*> bad;
        for (const MemberEvent* e : it->second) {
            if (e->status != ST_OK) bad.push_back(e);
        }
        if (bad.empty()) continue;
        ActionView av;
        av.slotId = sv.slotId;
        av.startTs = sv.startTs;
        av.endTs = sv.endTs;
        av.nonCredible = static_cast<u32>(bad.size());
        av.action = (sv.credible == 0) ? "mark_missing" : "retransmit";
        std::map<std::string, u32> reasonCount;
        std::vector<u32> uids;
        for (const MemberEvent* e : bad) {
            uids.push_back(e->uid);
            if (e->status == ST_REJECTED) reasonCount[e->category]++;
            else if (e->status == ST_RETRANS_DICT) reasonCount[CAT_DICT_OOB]++;
        }
        std::sort(uids.begin(), uids.end());
        for (u32 u : uids) {
            av.memberUids += std::to_string(u);
            av.memberUids += ',';
        }
        if (!av.memberUids.empty()) av.memberUids.pop_back();
        bool first = true;
        for (const auto& rc : reasonCount) {
            if (!first) av.reasons += ";";
            first = false;
            av.reasons += rc.first + "(" + std::to_string(rc.second) + ")";
        }
        out.push_back(av);
    }
    return out;
}

std::vector<RunView> buildRecoveryRuns(const std::vector<MemberEvent>& eventsIn) {
    std::vector<MemberEvent> evs = eventsIn;
    std::sort(evs.begin(), evs.end(), [](const MemberEvent& a, const MemberEvent& b) {
        return a.uid < b.uid;
    });
    std::vector<RunView> runs;
    u32 runId = 1;
    std::size_t i = 0;
    while (i < evs.size()) {
        if (evs[i].status != ST_REJECTED) { ++i; continue; }
        std::size_t j = i;
        std::map<std::string, u32> cats;
        while (j < evs.size() && evs[j].status == ST_REJECTED) {
            cats[evs[j].category]++;
            ++j;
        }
        RunView rv;
        rv.runId = runId++;
        rv.startUid = evs[i].uid;
        rv.endUid = evs[j - 1].uid;
        rv.runLength = static_cast<u32>(j - i);
        bool first = true;
        for (const auto& c : cats) {
            if (!first) rv.categories += ";";
            first = false;
            rv.categories += c.first + "x" + std::to_string(c.second);
        }
        for (std::size_t k = j; k < evs.size(); ++k) {
            if (evs[k].status == ST_OK) {
                rv.hasRecovery = true;
                rv.recoveryUid = evs[k].uid;
                rv.recoverySlotId = evs[k].slotId;
                rv.recoveryStartTs = evs[k].slotStartSec;
                break;
            }
        }
        runs.push_back(rv);
        i = j;
    }
    return runs;
}

// ---------------- CSV 视图写出 ----------------

static void writeRecordsCsv(const std::vector<MemberEvent>& events, const std::string& path) {
    std::vector<const MemberEvent*> recs;
    for (const auto& e : events) if (e.hasFields) recs.push_back(&e);
    std::sort(recs.begin(), recs.end(), [](const MemberEvent* a, const MemberEvent* b) {
        if (a->timestampSec != b->timestampSec) return a->timestampSec < b->timestampSec;
        if (a->buoyId != b->buoyId) return a->buoyId < b->buoyId;
        return a->uid < b->uid;
    });
    std::string s = "uid,buoy_id,slot_id,timestamp_sec,iso_time,wave_height_mm,"
                    "wind_speed_dmps,member_status\n";
    for (const MemberEvent* e : recs) {
        char line[256];
        std::snprintf(line, sizeof(line), "%u,%u,%u,%lld,%s,%d,%d,%s\n",
                      e->uid, e->buoyId, e->slotId,
                      static_cast<long long>(e->timestampSec),
                      isoTime(e->timestampSec).c_str(),
                      static_cast<int>(e->waveHeightMm),
                      static_cast<int>(e->windSpeedDmps), e->status.c_str());
        s += line;
    }
    writeFileText(path, s);
}

static void writeRefViolationsCsv(const std::vector<MemberEvent>& events, const std::string& path) {
    std::vector<RefHit> hits;
    for (const auto& e : events) for (const auto& h : e.violations) hits.push_back(h);
    std::sort(hits.begin(), hits.end(), [](const RefHit& a, const RefHit& b) {
        if (a.uid != b.uid) return a.uid < b.uid;
        if (a.blockIndex != b.blockIndex) return a.blockIndex < b.blockIndex;
        return a.chainPos < b.chainPos;
    });
    std::string s = "uid,buoy_id,slot_id,block_index,block_offset,chain_pos,ref_seq,"
                    "dict_slot,abs_offset\n";
    for (const RefHit& h : hits) {
        // 反查 buoy/slot
        u32 buoy = 0, slot = 0;
        for (const auto& e : events) if (e.uid == h.uid) { buoy = e.buoyId; slot = e.slotId; break; }
        char line[256];
        std::snprintf(line, sizeof(line), "%u,%u,%u,%u,%u,%u,%u,%u,%llu\n",
                      h.uid, buoy, slot, h.blockIndex, h.blockOffset, h.chainPos,
                      h.refSeq, h.dictSlot, static_cast<unsigned long long>(h.absOffset));
        s += line;
    }
    writeFileText(path, s);
}

static void writeRefAuditCsv(const std::vector<MemberEvent>& events, const std::string& path) {
    std::vector<RefHit> hits;
    for (const auto& e : events) for (const auto& h : e.refs) hits.push_back(h);
    std::sort(hits.begin(), hits.end(), [](const RefHit& a, const RefHit& b) {
        if (a.uid != b.uid) return a.uid < b.uid;
        if (a.blockIndex != b.blockIndex) return a.blockIndex < b.blockIndex;
        return a.chainPos < b.chainPos;
    });
    std::string s = "uid,block_index,block_offset,chain_pos,ref_seq,dict_slot,resolution\n";
    for (const RefHit& h : hits) {
        char line[200];
        std::snprintf(line, sizeof(line), "%u,%u,%u,%u,%u,%u,%s\n",
                      h.uid, h.blockIndex, h.blockOffset, h.chainPos, h.refSeq,
                      h.dictSlot, h.resolution.c_str());
        s += line;
    }
    writeFileText(path, s);
}

static void writeMemberLedgerCsv(const std::vector<MemberEvent>& events, const std::string& path) {
    std::vector<MemberEvent> evs = events;
    std::sort(evs.begin(), evs.end(), [](const MemberEvent& a, const MemberEvent& b) {
        return a.uid < b.uid;
    });
    std::string s = "uid,buoy_id,slot_id,timestamp_sec,iso_time,status,category,"
                    "hard_corrupt,has_local_override,ref_count,oob_count\n";
    for (const MemberEvent& e : evs) {
        char line[300];
        std::snprintf(line, sizeof(line),
                      "%u,%u,%u,%lld,%s,%s,%s,%d,%d,%u,%u\n",
                      e.uid, e.buoyId, e.slotId,
                      static_cast<long long>(e.timestampSec),
                      isoTime(e.timestampSec).c_str(),
                      e.status.c_str(), e.category.c_str(),
                      e.hardCorrupt ? 1 : 0, e.hasLocalOverride ? 1 : 0,
                      e.refCount, e.oobCount);
        s += line;
    }
    writeFileText(path, s);
}

static void writeSlotLedgerCsv(const std::vector<SlotView>& slots, const std::string& path) {
    std::string s = "slot_id,start_ts,end_ts,iso_start,member_total,credible,"
                    "ref_retransmit,hard_rejected,weight,slot_status\n";
    for (const SlotView& sv : slots) {
        char line[300];
        std::snprintf(line, sizeof(line), "%u,%lld,%lld,%s,%u,%u,%u,%u,%s,%s\n",
                      sv.slotId, static_cast<long long>(sv.startTs),
                      static_cast<long long>(sv.endTs), isoTime(sv.startTs).c_str(),
                      sv.total, sv.credible, sv.refRetransmit, sv.hardRejected,
                      formatWeight(sv.weight).c_str(), sv.status.c_str());
        s += line;
    }
    writeFileText(path, s);
}

static void writeIntervalsCsv(const std::vector<IntervalView>& ivs, const std::string& path) {
    std::string s = "interval_id,start_slot_id,start_ts,iso_start,end_slot_id,end_ts,"
                    "iso_end,slot_count,weight_min,weight_mean\n";
    for (const IntervalView& iv : ivs) {
        char line[320];
        std::snprintf(line, sizeof(line), "%u,%u,%lld,%s,%u,%lld,%s,%u,%s,%s\n",
                      iv.intervalId, iv.startSlotId, static_cast<long long>(iv.startTs),
                      isoTime(iv.startTs).c_str(), iv.endSlotId,
                      static_cast<long long>(iv.endTs), isoTime(iv.endTs).c_str(),
                      iv.slotCount, formatWeight(iv.weightMin).c_str(),
                      formatWeight(iv.weightMean).c_str());
        s += line;
    }
    writeFileText(path, s);
}

static void writeActionsCsv(const std::vector<ActionView>& acts, const std::string& path) {
    std::string s = "slot_id,start_ts,end_ts,iso_start,action,reasons,member_uids,"
                    "noncredible\n";
    for (const ActionView& a : acts) {
        char head[256];
        std::snprintf(head, sizeof(head), "%u,%lld,%lld,%s,%s,%s,",
                      a.slotId, static_cast<long long>(a.startTs),
                      static_cast<long long>(a.endTs), isoTime(a.startTs).c_str(),
                      a.action.c_str(), csvCell(a.reasons).c_str());
        s += head;
        s += csvCell(a.memberUids);
        s += ",";
        s += std::to_string(a.nonCredible);
        s += "\n";
    }
    writeFileText(path, s);
}

static void writeRunsCsv(const std::vector<RunView>& runs, const std::string& path) {
    std::string s = "run_id,start_uid,end_uid,run_length,categories,recovery_uid,"
                    "recovery_slot_id,recovery_start_ts,recovery_iso\n";
    for (const RunView& r : runs) {
        char line[320];
        if (r.hasRecovery) {
            std::snprintf(line, sizeof(line),
                          "%u,%u,%u,%u,%s,%u,%u,%lld,%s\n",
                          r.runId, r.startUid, r.endUid, r.runLength,
                          csvCell(r.categories).c_str(), r.recoveryUid,
                          r.recoverySlotId, static_cast<long long>(r.recoveryStartTs),
                          isoTime(r.recoveryStartTs).c_str());
        } else {
            std::snprintf(line, sizeof(line),
                          "%u,%u,%u,%u,%s,,,,\n",
                          r.runId, r.startUid, r.endUid, r.runLength,
                          csvCell(r.categories).c_str());
        }
        s += line;
    }
    writeFileText(path, s);
}

static void writeLedgerJsonl(const std::vector<MemberEvent>& events, const std::string& path) {
    std::vector<MemberEvent> evs = events;
    std::sort(evs.begin(), evs.end(), [](const MemberEvent& a, const MemberEvent& b) {
        return a.uid < b.uid;
    });
    std::string s;
    for (const MemberEvent& e : evs) {
        s += "{\"uid\":" + std::to_string(e.uid) +
             ",\"buoy_id\":" + std::to_string(e.buoyId) +
             ",\"slot_id\":" + std::to_string(e.slotId) +
             ",\"timestamp_sec\":" + std::to_string(e.timestampSec) +
             ",\"iso_time\":\"" + isoTime(e.timestampSec) + "\"" +
             ",\"wave_height_mm\":" + std::to_string(e.waveHeightMm) +
             ",\"wind_speed_dmps\":" + std::to_string(e.windSpeedDmps) +
             ",\"has_fields\":" + std::string(e.hasFields ? "true" : "false") +
             ",\"status\":\"" + jsonEscape(e.status) + "\"" +
             ",\"category\":\"" + jsonEscape(e.category) + "\"" +
             ",\"hard_corrupt\":" + std::string(e.hardCorrupt ? "true" : "false") +
             ",\"has_local_override\":" + std::string(e.hasLocalOverride ? "true" : "false") +
             ",\"ref_count\":" + std::to_string(e.refCount) +
             ",\"oob_count\":" + std::to_string(e.oobCount) +
             ",\"refs\":[";
        for (std::size_t i = 0; i < e.refs.size(); ++i) {
            const RefHit& h = e.refs[i];
            if (i) s += ",";
            s += "{\"block_index\":" + std::to_string(h.blockIndex) +
                 ",\"block_offset\":" + std::to_string(h.blockOffset) +
                 ",\"chain_pos\":" + std::to_string(h.chainPos) +
                 ",\"ref_seq\":" + std::to_string(h.refSeq) +
                 ",\"dict_slot\":" + std::to_string(h.dictSlot) +
                 ",\"abs_offset\":" + std::to_string(h.absOffset) +
                 ",\"resolution\":\"" + jsonEscape(h.resolution) + "\"}";
        }
        s += "],\"violations\":[";
        for (std::size_t i = 0; i < e.violations.size(); ++i) {
            const RefHit& h = e.violations[i];
            if (i) s += ",";
            s += "{\"block_index\":" + std::to_string(h.blockIndex) +
                 ",\"block_offset\":" + std::to_string(h.blockOffset) +
                 ",\"chain_pos\":" + std::to_string(h.chainPos) +
                 ",\"ref_seq\":" + std::to_string(h.refSeq) +
                 ",\"dict_slot\":" + std::to_string(h.dictSlot) +
                 ",\"abs_offset\":" + std::to_string(h.absOffset) + "}";
        }
        s += "]}\n";
    }
    writeFileText(path, s);
}

void writeViews(const std::vector<MemberEvent>& events, const std::string& outDir, bool heavy) {
    ensureDir(outDir);
    auto slots = buildSlotViews(events);
    auto intervals = buildIntervals(slots);
    auto actions = buildActions(events, slots);
    auto runs = buildRecoveryRuns(events);

    writeRecordsCsv(events, outDir + "/records.csv");
    writeRefViolationsCsv(events, outDir + "/ref_violations.csv");
    writeMemberLedgerCsv(events, outDir + "/member_ledger.csv");
    writeSlotLedgerCsv(slots, outDir + "/slot_ledger.csv");
    writeIntervalsCsv(intervals, outDir + "/usable_intervals.csv");
    writeActionsCsv(actions, outDir + "/action_list.csv");
    writeRunsCsv(runs, outDir + "/recovery_runs.csv");
    if (heavy) {
        writeEventsCsv(events, outDir + "/events.csv");
        writeRefAuditCsv(events, outDir + "/dict_ref_audit.csv");
        writeLedgerJsonl(events, outDir + "/ledger.jsonl");
    }
}

void writeTruthAccounts(const std::vector<MemberEvent>& events,
                        const std::vector<SlotView>& slots,
                        const std::vector<IntervalView>& intervals,
                        const std::vector<ActionView>& actions,
                        const std::vector<RunView>& runs,
                        const std::string& dir) {
    (void)events;
    ensureDir(dir);
    writeSlotLedgerCsv(slots, dir + "/truth_slot_ledger.csv");
    writeIntervalsCsv(intervals, dir + "/truth_intervals.csv");
    writeActionsCsv(actions, dir + "/truth_actions.csv");
    writeRunsCsv(runs, dir + "/truth_runs.csv");
}

} // namespace ba
