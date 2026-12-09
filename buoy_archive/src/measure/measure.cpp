// buoy-measure：对照测量与验收程序（纯 C++ 标准库）
//   verify  —— 内核输出 vs 生成器独立真值：字段/引用定位/类别/恢复起点/账目
//   split   —— 整卷 vs 4/16/64 成员切分 vs 边界/内部字节切点切分的一致性
//   bench   —— 多档畸形占比与规模下的端到端耗时与峰值 RSS
//   all     —— 依次执行上述三项并写出 VERIFICATION_REPORT.md / gate_results.json
#include "core/trust.hpp"

#include <cstdlib>
#include <cctype>
#include <map>
#include <set>

using namespace ba;

namespace {

// ---------------- 进程执行与计时 ----------------

struct ProcResult {
    int status = -1;
    double wallMs = 0.0;
};

ProcResult runShellTimed(const std::string& cmd) {
    double t0 = nowMs();
    int st = std::system(cmd.c_str());
    double dt = nowMs() - t0;
    return {st, dt};
}

std::string quote(const std::string& p) { return "'" + p + "'"; }

ProcResult runKernel(const std::string& kernel, const std::string& sub,
                     const std::string& inArg, const std::string& outDir,
                     const std::string& logPath, bool quiet = true, bool light = false) {
    ensureDir(std::filesystem::path(outDir).parent_path().string());
    ensureDir(outDir);
    std::string cmd = quote(kernel) + " " + sub + " ";
    if (sub == "process") cmd += "--archive " + quote(inArg) + " ";
    else cmd += "--events " + quote(inArg) + " ";
    cmd += "--outdir " + quote(outDir);
    if (quiet) cmd += " --quiet";
    if (light) cmd += " --light";
    cmd += " >" + quote(logPath) + " 2>&1";
    return runShellTimed(cmd);
}

long jsonLong(const std::string& text, const std::string& key, long def = -1) {
    std::string pat = "\"" + key + "\"";
    std::size_t p = text.find(pat);
    if (p == std::string::npos) return def;
    p = text.find(':', p + pat.size());
    if (p == std::string::npos) return def;
    ++p;
    while (p < text.size() && std::isspace(static_cast<unsigned char>(text[p]))) ++p;
    return std::strtol(text.c_str() + p, nullptr, 10);
}

double jsonDouble(const std::string& text, const std::string& key, double def = -1.0) {
    std::string pat = "\"" + key + "\"";
    std::size_t p = text.find(pat);
    if (p == std::string::npos) return def;
    p = text.find(':', p + pat.size());
    if (p == std::string::npos) return def;
    ++p;
    while (p < text.size() && std::isspace(static_cast<unsigned char>(text[p]))) ++p;
    return std::strtod(text.c_str() + p, nullptr);
}

struct KernelStats {
    double elapsedMs = 0;
    long rssKb = -1;
    long members = 0;
};

KernelStats readKernelSummary(const std::string& outDir) {
    KernelStats ks;
    std::string p = outDir + "/summary.json";
    if (std::filesystem::exists(p)) {
        std::string t = readFileText(p);
        ks.elapsedMs = jsonDouble(t, "elapsed_ms", 0);
        ks.rssKb = jsonLong(t, "peak_rss_kb", -1);
        ks.members = jsonLong(t, "member_count", 0);
    }
    return ks;
}

// ---------------- 语义比对 ----------------

std::vector<std::string> csvCanonicalRows(const std::string& path,
                                          std::vector<std::string>* headerOut) {
    CsvTable t = CsvTable::load(path);
    if (headerOut) *headerOut = t.header;
    std::vector<std::string> rows;
    rows.reserve(t.rows.size());
    for (const auto& r : t.rows) {
        std::string joined;
        for (std::size_t i = 0; i < r.size(); ++i) {
            if (i) joined += ',';
            joined += r[i];
        }
        rows.push_back(joined);
    }
    std::sort(rows.begin(), rows.end());
    return rows;
}

long semanticDiffCsv(const std::string& a, const std::string& b, long* headerDiff = nullptr) {
    std::vector<std::string> ha, hb;
    auto ra = csvCanonicalRows(a, &ha);
    auto rb = csvCanonicalRows(b, &hb);
    long hd = 0;
    if (ha.size() != hb.size()) hd += static_cast<long>(std::llabs(
        static_cast<long long>(ha.size()) - static_cast<long long>(hb.size())));
    else for (std::size_t i = 0; i < ha.size(); ++i) if (ha[i] != hb[i]) ++hd;
    if (headerDiff) *headerDiff = hd;
    long diff = 0;
    std::size_t n = std::min(ra.size(), rb.size());
    for (std::size_t i = 0; i < n; ++i) if (ra[i] != rb[i]) ++diff;
    diff += static_cast<long>(std::llabs(static_cast<long long>(ra.size()) -
                                         static_cast<long long>(rb.size())));
    return diff;
}

long semanticDiffLines(const std::string& a, const std::string& b) {
    std::vector<std::string> la, lb;
    std::ifstream ia(a), ib(b);
    std::string line;
    while (std::getline(ia, line)) { if (!line.empty()) la.push_back(line); }
    while (std::getline(ib, line)) { if (!line.empty()) lb.push_back(line); }
    std::sort(la.begin(), la.end());
    std::sort(lb.begin(), lb.end());
    long diff = 0;
    std::size_t n = std::min(la.size(), lb.size());
    for (std::size_t i = 0; i < n; ++i) if (la[i] != lb[i]) ++diff;
    diff += static_cast<long>(std::llabs(static_cast<long long>(la.size()) -
                                         static_cast<long long>(lb.size())));
    return diff;
}

double medianVec(std::vector<double> v) {
    std::sort(v.begin(), v.end());
    if (v.empty()) return 0;
    return v[v.size() / 2];
}
double maxVec(const std::vector<double>& v) { return v.empty() ? 0 : *std::max_element(v.begin(), v.end()); }

// 按列投影后的语义比对（用于忽略切分卷中随分片坐标变化的 abs_offset 列）
long semanticDiffCsvIgnore(const std::string& a, const std::string& b,
                           const std::set<std::string>& ignoreCols) {
    CsvTable ta = CsvTable::load(a);
    CsvTable tb = CsvTable::load(b);
    std::vector<std::size_t> ka, kb;
    for (std::size_t i = 0; i < ta.header.size(); ++i)
        if (!ignoreCols.count(ta.header[i])) ka.push_back(i);
    for (std::size_t i = 0; i < tb.header.size(); ++i)
        if (!ignoreCols.count(tb.header[i])) kb.push_back(i);
    if (ka.size() != kb.size()) return 1000000 + std::llabs(
        static_cast<long long>(ka.size()) - static_cast<long long>(kb.size()));
    std::vector<std::string> ra, rb;
    auto project = [](const CsvTable& t, const std::vector<std::size_t>& keep,
                      const std::vector<std::vector<std::string>>& rows) {
        std::vector<std::string> out;
        for (const auto& r : rows) {
            std::string s;
            for (std::size_t k = 0; k < keep.size(); ++k) {
                if (k) s += ',';
                std::size_t idx = keep[k];
                s += idx < r.size() ? r[idx] : "";
            }
            out.push_back(s);
        }
        std::sort(out.begin(), out.end());
        return out;
    };
    ra = project(ta, ka, ta.rows);
    rb = project(tb, kb, tb.rows);
    long diff = 0;
    std::size_t n = std::min(ra.size(), rb.size());
    for (std::size_t i = 0; i < n; ++i) if (ra[i] != rb[i]) ++diff;
    diff += static_cast<long>(std::llabs(static_cast<long long>(ra.size()) -
                                         static_cast<long long>(rb.size())));
    return diff;
}

std::vector<std::string> listSubdirs(const std::string& dir) {
    std::vector<std::string> out;
    if (!std::filesystem::exists(dir)) return out;
    for (const auto& e : std::filesystem::directory_iterator(dir)) {
        if (e.is_directory()) out.push_back(e.path().filename().string());
    }
    std::sort(out.begin(), out.end());
    return out;
}

// ---------------- verify 阶段 ----------------

struct SchemeVerify {
    std::string name;
    long fieldDiff = 0, missingWellformed = 0, extraRecords = 0;
    long truthRefs = 0, kernelRefs = 0, refMatched = 0, slotMismatch = 0;
    double refAccuracy = 0;
    long legalRefFlaggedOob = 0, misflagOverrideMembers = 0, localOnNonOverride = 0;
    long truthRuns = 0, kernelRuns = 0, runBoundaryMatch = 0, recoveryCorrect = 0;
    double recoveryAccuracy = 0;
    long categoryMismatch = 0;
    long ledgerDiff = 0;
    bool pass = false;
};

SchemeVerify verifyOneScheme(const std::string& root, const std::string& kernel,
                            const std::string& name) {
    SchemeVerify sv;
    sv.name = name;
    std::string sdir = root + "/schemes/" + name;
    std::string arc = sdir + "/archive.buoyarc";
    std::string adir = root + "/accounts/" + name;
    std::string logp = root + "/accounts/" + name + ".kernel.log";
    ensureDir(root + "/accounts");
    ProcResult pr = runKernel(kernel, "process", arc, adir, logp);
    if (pr.status != 0) {
        std::fprintf(stderr, "[verify] kernel failed for %s (status=%d), see %s\n",
                     name.c_str(), pr.status, logp.c_str());
        return sv;
    }

    CsvTable tf = CsvTable::load(sdir + "/truth_fields.csv");
    CsvTable rec = CsvTable::load(adir + "/records.csv");
    std::unordered_map<std::string, const std::vector<std::string>*> recByUid;
    for (const auto& r : rec.rows) recByUid[rec.get(r, "uid")] = &r;
    std::set<std::string> kernelUids;
    for (const auto& r : rec.rows) kernelUids.insert(rec.get(r, "uid"));

    std::set<std::string> wellformedUids;
    for (const auto& t : tf.rows) {
        std::string uid = tf.get(t, "uid");
        bool hard = tf.get(t, "gt_hard_corrupt") == "1";
        if (!hard) {
            wellformedUids.insert(uid);
            auto it = recByUid.find(uid);
            if (it == recByUid.end()) { ++sv.missingWellformed; continue; }
            const auto* k = it->second;
            const char* fields[4] = {"buoy_id", "timestamp_sec", "wave_height_mm", "wind_speed_dmps"};
            for (const char* f : fields) {
                if (rec.get(*k, f) != tf.get(t, f)) ++sv.fieldDiff;
            }
        }
    }
    for (const std::string& u : kernelUids) {
        auto it = tf.col.find("uid"); (void)it;
        bool truthHard = false, truthExists = false;
        for (const auto& t : tf.rows) {
            if (tf.get(t, "uid") == u) { truthExists = true; truthHard = tf.get(t, "gt_hard_corrupt") == "1"; break; }
        }
        if (!truthExists || truthHard) ++sv.extraRecords;
    }

    // 越界引用位置
    CsvTable tr = CsvTable::load(sdir + "/truth_refs.csv");
    CsvTable kv = CsvTable::load(adir + "/ref_violations.csv");
    sv.truthRefs = static_cast<long>(tr.rows.size());
    sv.kernelRefs = static_cast<long>(kv.rows.size());
    std::map<std::string, std::string> truthKeySlot;
    for (const auto& r : tr.rows) {
        std::string key = tr.get(r, "uid") + "|" + tr.get(r, "block_index") + "|" +
                          tr.get(r, "block_offset") + "|" + tr.get(r, "chain_pos");
        truthKeySlot[key] = tr.get(r, "dict_slot");
    }
    std::set<std::string> kernelKeys;
    for (const auto& r : kv.rows) {
        std::string key = kv.get(r, "uid") + "|" + kv.get(r, "block_index") + "|" +
                          kv.get(r, "block_offset") + "|" + kv.get(r, "chain_pos");
        kernelKeys.insert(key);
        auto it = truthKeySlot.find(key);
        if (it != truthKeySlot.end()) {
            ++sv.refMatched;
            if (kv.get(r, "dict_slot") != it->second) ++sv.slotMismatch;
        }
    }
    sv.refAccuracy = sv.truthRefs ? static_cast<double>(sv.refMatched) / sv.truthRefs : 1.0;

    // 合法引用 vs 越界区分（含本地覆写）
    CsvTable au = CsvTable::load(adir + "/dict_ref_audit.csv");
    CsvTable mt = CsvTable::load(sdir + "/truth_member_trust.csv");
    std::set<std::string> overrideUids;
    for (const auto& r : mt.rows) if (mt.get(r, "has_local_override") == "1")
        overrideUids.insert(mt.get(r, "uid"));
    std::set<std::string> violKeys(kernelKeys.begin(), kernelKeys.end());
    std::set<std::string> misflagUids;
    long localRefs = 0, sharedRefs = 0;
    for (const auto& r : au.rows) {
        std::string res = au.get(r, "resolution");
        std::string key = au.get(r, "uid") + "|" + au.get(r, "block_index") + "|" +
                          au.get(r, "chain_pos");
        // 违规表键含 block_offset；用 uid|block|chain 近似连接即可定位同一 token
        bool inViol = false;
        for (const std::string& vk : violKeys) {
            std::vector<std::string> parts;
            std::string cur;
            for (char c : vk) { if (c == '|') { parts.push_back(cur); cur.clear(); } else cur += c; }
            parts.push_back(cur);
            if (parts.size() >= 4 && parts[0] == au.get(r, "uid") &&
                parts[1] == au.get(r, "block_index") && parts[3] == au.get(r, "chain_pos")) {
                inViol = true; break;
            }
        }
        if (res == "local") {
            ++localRefs;
            if (!overrideUids.count(au.get(r, "uid"))) ++sv.localOnNonOverride;
            if (inViol) { ++sv.legalRefFlaggedOob; misflagUids.insert(au.get(r, "uid")); }
        } else if (res == "shared") {
            ++sharedRefs;
            if (inViol) ++sv.legalRefFlaggedOob;
        }
    }
    sv.misflagOverrideMembers = static_cast<long>(misflagUids.size());

    // 拒收类别逐成员一致
    CsvTable ml = CsvTable::load(adir + "/member_ledger.csv");
    std::unordered_map<std::string, const std::vector<std::string>*> mlByUid;
    for (const auto& r : ml.rows) mlByUid[ml.get(r, "uid")] = &r;
    for (const auto& r : mt.rows) {
        if (mt.get(r, "gt_status") != "rejected") continue;
        auto it = mlByUid.find(mt.get(r, "uid"));
        if (it == mlByUid.end() || ml.get(*it->second, "category") != mt.get(r, "gt_category"))
            ++sv.categoryMismatch;
    }

    // 连续损坏恢复起点
    CsvTable trn = CsvTable::load(sdir + "/truth_runs.csv");
    CsvTable krn = CsvTable::load(adir + "/recovery_runs.csv");
    sv.truthRuns = static_cast<long>(trn.rows.size());
    sv.kernelRuns = static_cast<long>(krn.rows.size());
    std::map<std::string, std::string> truthRecovery;
    std::set<std::string> truthRunKeys;
    for (const auto& r : trn.rows) {
        std::string key = trn.get(r, "start_uid") + "|" + trn.get(r, "end_uid");
        truthRunKeys.insert(key);
        truthRecovery[key] = trn.get(r, "recovery_start_ts");
    }
    for (const auto& r : krn.rows) {
        std::string key = krn.get(r, "start_uid") + "|" + krn.get(r, "end_uid");
        if (truthRunKeys.count(key)) {
            ++sv.runBoundaryMatch;
            if (krn.get(r, "recovery_start_ts") == truthRecovery[key]) ++sv.recoveryCorrect;
        }
    }
    sv.recoveryAccuracy = sv.truthRuns ?
        static_cast<double>(sv.recoveryCorrect) / sv.truthRuns : 1.0;

    // 账目视图一致性
    sv.ledgerDiff += semanticDiffCsv(adir + "/slot_ledger.csv", sdir + "/truth_slot_ledger.csv");
    sv.ledgerDiff += semanticDiffCsv(adir + "/usable_intervals.csv", sdir + "/truth_intervals.csv");
    sv.ledgerDiff += semanticDiffCsv(adir + "/action_list.csv", sdir + "/truth_actions.csv");
    sv.ledgerDiff += semanticDiffCsv(adir + "/recovery_runs.csv", sdir + "/truth_runs.csv");

    sv.pass = sv.fieldDiff == 0 && sv.missingWellformed == 0 && sv.extraRecords == 0 &&
              sv.refAccuracy >= 0.98 && sv.slotMismatch == 0 &&
              sv.legalRefFlaggedOob == 0 && sv.misflagOverrideMembers == 0 &&
              sv.localOnNonOverride == 0 && sv.categoryMismatch == 0 &&
              sv.ledgerDiff == 0 && sv.runBoundaryMatch == sv.truthRuns &&
              sv.recoveryAccuracy >= 0.95;
    std::printf("[verify] %-10s fields diff=%ld missing=%ld extra=%ld ref=%ld/%ld(%.3f) "
                "misflagOverride=%ld catDiff=%ld rec=%ld/%ld(%.3f) ledgerDiff=%ld pass=%s\n",
                name.c_str(), sv.fieldDiff, sv.missingWellformed, sv.extraRecords,
                sv.refMatched, sv.truthRefs, sv.refAccuracy, sv.misflagOverrideMembers,
                sv.categoryMismatch, sv.recoveryCorrect, sv.truthRuns, sv.recoveryAccuracy,
                sv.ledgerDiff, sv.pass ? "PASS" : "FAIL");
    return sv;
}

std::string verifyReportJson(const std::vector<SchemeVerify>& svs, bool gate3Pair) {
    std::string j = "{\n  \"stage\": \"verify\",\n  \"schemes\": [\n";
    for (std::size_t i = 0; i < svs.size(); ++i) {
        const SchemeVerify& s = svs[i];
        j += "    {\"name\": \"" + s.name + "\", \"pass\": " + std::string(s.pass ? "true" : "false") +
             ", \"field_diff\": " + std::to_string(s.fieldDiff) +
             ", \"missing_wellformed\": " + std::to_string(s.missingWellformed) +
             ", \"extra_records\": " + std::to_string(s.extraRecords) +
             ", \"truth_refs\": " + std::to_string(s.truthRefs) +
             ", \"ref_matched\": " + std::to_string(s.refMatched) +
             ", \"ref_accuracy\": " + std::to_string(s.refAccuracy) +
             ", \"slot_mismatch\": " + std::to_string(s.slotMismatch) +
             ", \"misflag_override_members\": " + std::to_string(s.misflagOverrideMembers) +
             ", \"legal_ref_flagged_oob\": " + std::to_string(s.legalRefFlaggedOob) +
             ", \"category_mismatch\": " + std::to_string(s.categoryMismatch) +
             ", \"truth_runs\": " + std::to_string(s.truthRuns) +
             ", \"recovery_correct\": " + std::to_string(s.recoveryCorrect) +
             ", \"recovery_accuracy\": " + std::to_string(s.recoveryAccuracy) +
             ", \"ledger_diff\": " + std::to_string(s.ledgerDiff) + "}" +
             (i + 1 < svs.size() ? "," : "") + "\n";
    }
    j += "  ]\n";
    (void)gate3Pair;
    return j + "}\n";
}

bool runVerify(const std::string& root, const std::string& kernel,
               const std::string& reportDir, std::vector<SchemeVerify>* outSvs = nullptr) {
    ensureDir(reportDir);
    auto names = listSubdirs(root + "/schemes");
    std::vector<SchemeVerify> svs;
    bool allPass = true;
    for (const std::string& n : names) {
        if (!std::filesystem::exists(root + "/schemes/" + n + "/archive.buoyarc")) continue;
        svs.push_back(verifyOneScheme(root, kernel, n));
        allPass = allPass && svs.back().pass;
    }
    // 需求 3 的跨档对比门槛：r20_run2 vs r50_run6
    double acc20 = -1, acc50 = -1;
    for (const auto& s : svs) {
        if (s.name == "r20_run2") acc20 = s.recoveryAccuracy;
        if (s.name == "r50_run6") acc50 = s.recoveryAccuracy;
    }
    bool gate3 = acc20 >= 0.95 && acc50 >= 0.95 && (acc20 - acc50) <= 0.03 + 1e-9;
    allPass = allPass && gate3 && acc20 >= 0 && acc50 >= 0;
    writeFileText(reportDir + "/gate_report.json", verifyReportJson(svs, gate3));

    std::string md = "# 正确性闸门报告（verify）\n\n";
    md += "| 方案 | 字段差异 | 良构丢失 | 多余记录 | 越界定位一致率 | 覆写误判成员 | 类别差异 | 恢复起点一致率 | 账目差异 | 结论 |\n";
    md += "|---|--:|--:|--:|--:|--:|--:|--:|--:|:--:|\n";
    for (const auto& s : svs) {
        char row[512];
        std::snprintf(row, sizeof(row),
                      "| %s | %ld | %ld | %ld | %.4f (%ld/%ld) | %ld | %ld | %.4f (%ld/%ld) | %ld | %s |\n",
                      s.name.c_str(), s.fieldDiff, s.missingWellformed, s.extraRecords,
                      s.refAccuracy, s.refMatched, s.truthRefs, s.misflagOverrideMembers,
                      s.categoryMismatch, s.recoveryAccuracy, s.recoveryCorrect, s.truthRuns,
                      s.ledgerDiff, s.pass ? "PASS" : "FAIL");
        md += row;
    }
    char g[256];
    std::snprintf(g, sizeof(g),
                  "\n**需求3 跨档恢复起点**：20%%/连续2 = %.4f，50%%/连续6 = %.4f，"
                  "下降 %.4f 个百分点；门槛：两档均 ≥0.95 且下降 ≤0.03 → %s\n",
                  acc20, acc50, acc20 - acc50, gate3 ? "PASS" : "FAIL");
    md += g;
    md += "\n**总判定**：" + std::string(allPass ? "ALL PASS" : "FAIL") + "\n";
    writeFileText(reportDir + "/gate_report.md", md);
    std::printf("[verify] overall=%s gate3=%s (acc20=%.4f acc50=%.4f drop=%.4f)\n",
                allPass ? "PASS" : "FAIL", gate3 ? "PASS" : "FAIL", acc20, acc50, acc20 - acc50);
    if (outSvs) *outSvs = svs;
    return allPass;
}

// ---------------- split 阶段 ----------------

struct SplitModeResult {
    std::string scheme;
    std::string mode;
    std::string cutKind;
    int shards = 0;
    long totalDiff = 0;
    std::map<std::string, long> perFile;
    bool pass = false;
};

struct ChunkPlan {
    std::vector<std::vector<u32>> shardUids;
    std::vector<u64> cuts;
    std::string cutKind;
};

ChunkPlan planMemberShards(u32 M, int parts) {
    ChunkPlan p;
    p.cutKind = "members_" + std::to_string(parts);
    p.shardUids.resize(parts);
    for (int i = 0; i < parts; ++i) {
        u32 lo = static_cast<u32>(static_cast<u64>(i) * M / parts);
        u32 hi = static_cast<u32>(static_cast<u64>(i + 1) * M / parts);
        for (u32 u = lo; u < hi; ++u) p.shardUids[i].push_back(u);
    }
    return p;
}

ChunkPlan planCutShards(const VolumeInfo& info, const std::string& kind) {
    ChunkPlan p;
    p.cutKind = kind;
    const u32 M = info.memberCount;
    std::vector<u64> cuts;
    if (kind == "cuts_boundary") {
        u32 fracs[3] = {M / 4, M / 2, (3 * M) / 4};
        for (u32 u : fracs) cuts.push_back(info.dir[u].frameOffset);
    } else {
        u32 fracs[3] = {M / 6, M / 2, (5 * M) / 6};
        for (u32 u : fracs) cuts.push_back(info.dir[u].frameOffset + info.dir[u].frameSize / 2);
    }
    std::sort(cuts.begin(), cuts.end());
    cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());
    p.cuts = cuts;
    int K = static_cast<int>(cuts.size()) + 1;
    p.shardUids.resize(K);
    for (u32 u = 0; u < M; ++u) {
        u64 off = info.dir[u].frameOffset;
        int shard = 0;
        for (std::size_t c = 0; c < cuts.size(); ++c)
            if (off >= cuts[c]) shard = static_cast<int>(c) + 1;
        p.shardUids[shard].push_back(u);
    }
    return p;
}

std::vector<std::string> buildChunks(const std::string& arc, const std::string& chunksDir,
                                     const ChunkPlan& plan, const VolumeInfo& info) {
    ensureDir(chunksDir);
    VolumeReader reader;
    if (!reader.open(arc)) fail("cannot reopen archive for split: " + arc);
    std::vector<std::string> paths;
    for (std::size_t j = 0; j < plan.shardUids.size(); ++j) {
        std::vector<MemberFrame> frames;
        frames.reserve(plan.shardUids[j].size());
        for (u32 u : plan.shardUids[j]) {
            const DirEntry& d = info.dir[u];
            MemberFrame mf;
            mf.uid = d.uid; mf.buoyId = d.buoyId; mf.slotId = d.slotId; mf.flags = d.flags;
            mf.payloadDeclLen = d.payloadDeclLen; mf.blockCount = d.blockCount;
            mf.crc32 = d.crc32;
            mf.bytes = reader.readFrame(u);
            frames.push_back(std::move(mf));
        }
        std::vector<u8> chunk = buildVolumeBytes(info.seed, info.baseTimeSec,
                                                 info.slotDurationSec, info.buoys,
                                                 info.slots, info.dict, frames);
        char name[64];
        std::snprintf(name, sizeof(name), "chunk_%03zu.buoyarc", j);
        std::string path = chunksDir + "/" + name;
        writeFileBytes(path, chunk);
        paths.push_back(path);
    }
    return paths;
}

// 切分一致性比对的视图产物。ref_violations 的 abs_offset 是投喂文件内坐标，
// 切分卷与整卷不同；稳定追溯键为 (uid, block_index, block_offset, chain_pos)，
// 因此该文件按列投影时忽略 abs_offset。events.csv/ledger.jsonl 为中间/富事件
// 产物（同样含投喂坐标），其结论已由下列视图完整覆盖，不参与逐条比对。
static const std::vector<std::string> VIEW_ARTIFACTS = {
    "records.csv", "dict_ref_audit.csv", "member_ledger.csv",
    "slot_ledger.csv", "usable_intervals.csv", "action_list.csv", "recovery_runs.csv"};

SplitModeResult runSplitMode(const std::string& root, const std::string& kernel,
                             const std::string& reportDir, const std::string& scheme,
                             const std::string& mode) {
    SplitModeResult res;
    res.scheme = scheme;
    res.mode = mode;
    std::string sdir = root + "/schemes/" + scheme;
    std::string arc = sdir + "/archive.buoyarc";
    std::string modeDir = reportDir + "/split/" + scheme + "/" + mode;
    std::string wholeDir = reportDir + "/split/" + scheme + "/whole";
    ensureDir(modeDir);

    // whole（每个 scheme 只算一次：若已存在 summary 则复用）
    if (!std::filesystem::exists(wholeDir + "/summary.json")) {
        ProcResult pr = runKernel(kernel, "process", arc, wholeDir,
                                  reportDir + "/split/" + scheme + "/whole.log");
        if (pr.status != 0) { std::fprintf(stderr, "[split] whole failed %s\n", scheme.c_str()); return res; }
    }

    VolumeReader reader;
    reader.open(arc);
    const VolumeInfo& info = reader.info();
    ChunkPlan plan;
    if (mode.rfind("members_", 0) == 0) {
        int parts = std::stoi(mode.substr(8));
        plan = planMemberShards(info.memberCount, parts);
    } else {
        plan = planCutShards(info, mode);
    }
    res.cutKind = plan.cutKind;
    res.shards = static_cast<int>(plan.shardUids.size());

    std::string chunksDir = modeDir + "/chunks";
    std::string shardsDir = modeDir + "/shards";
    auto chunkPaths = buildChunks(arc, chunksDir, plan, info);

    // 记录切分清单（切点是否落在成员内部由调用方/报告描述；这里存切点与每片 uid）
    {
        std::string man = "{\n  \"mode\": \"" + mode + "\",\n  \"shards\": " +
                          std::to_string(res.shards) + ",\n  \"cuts\": [";
        for (std::size_t i = 0; i < plan.cuts.size(); ++i)
            man += (i ? ", " : "") + std::to_string(plan.cuts[i]);
        man += "],\n  \"shard_uids\": [\n";
        for (std::size_t j = 0; j < plan.shardUids.size(); ++j) {
            man += "    [";
            for (std::size_t k = 0; k < plan.shardUids[j].size(); ++k)
                man += (k ? "," : "") + std::to_string(plan.shardUids[j][k]);
            man += std::string("]") + (j + 1 < plan.shardUids.size() ? "," : "") + "\n";
        }
        man += "  ]\n}\n";
        writeFileText(modeDir + "/split_manifest.json", man);
    }

    for (std::size_t j = 0; j < chunkPaths.size(); ++j) {
        char outName[64], logName[64];
        std::snprintf(outName, sizeof(outName), "shard_%03zu", j);
        std::snprintf(logName, sizeof(logName), "shard_%03zu.log", j);
        std::string outDir = shardsDir + "/" + outName;
        std::string logPath = modeDir + "/" + logName;
        ProcResult pr = runKernel(kernel, "process", chunkPaths[j], outDir, logPath);
        if (pr.status != 0) {
            std::fprintf(stderr, "[split] shard %s/%s/%zu failed\n", scheme.c_str(), mode.c_str(), j);
        }
    }

    // 合并各片 events.csv（表头只保留一份）
    std::string mergedEvents = modeDir + "/merged_events.csv";
    std::string merged;
    bool headerWritten = false;
    for (std::size_t j = 0; j < chunkPaths.size(); ++j) {
        char outName[64];
        std::snprintf(outName, sizeof(outName), "shard_%03zu", j);
        std::string ep = shardsDir + "/" + std::string(outName) + "/events.csv";
        std::ifstream in(ep);
        std::string line;
        bool first = true;
        while (std::getline(in, line)) {
            if (line.empty()) continue;
            if (first) {
                first = false;
                if (!headerWritten) { merged += line + "\n"; headerWritten = true; }
                continue; // 跳过各片表头
            }
            merged += line + "\n";
        }
    }
    writeFileText(mergedEvents, merged);

    std::string mergedViews = modeDir + "/merged_views";
    std::string aggLog = modeDir + "/aggregate.log";
    ProcResult ap = runKernel(kernel, "aggregate", mergedEvents, mergedViews, aggLog);
    if (ap.status != 0) {
        std::fprintf(stderr, "[split] aggregate failed %s/%s\n", scheme.c_str(), mode.c_str());
        return res;
    }

    for (const std::string& art : VIEW_ARTIFACTS) {
        long d = semanticDiffCsv(wholeDir + "/" + art, mergedViews + "/" + art);
        res.perFile[art] = d;
        res.totalDiff += d;
    }
    {
        std::set<std::string> ignoreAbs = {"abs_offset"};
        long d = semanticDiffCsvIgnore(wholeDir + "/ref_violations.csv",
                                       mergedViews + "/ref_violations.csv", ignoreAbs);
        res.perFile["ref_violations.csv(ignore abs_offset)"] = d;
        res.totalDiff += d;
    }
    res.pass = res.totalDiff == 0;
    std::printf("[split] %-10s %-16s shards=%-3d diff=%ld %s\n",
                scheme.c_str(), mode.c_str(), res.shards, res.totalDiff,
                res.pass ? "PASS" : "FAIL");
    return res;
}

bool runSplit(const std::string& root, const std::string& kernel,
              const std::string& reportDir, const std::vector<std::string>& schemes,
              std::vector<SplitModeResult>* outResults = nullptr) {
    ensureDir(reportDir);
    std::vector<std::string> modes = {"members_4", "members_16", "members_64",
                                       "cuts_boundary", "cuts_internal"};
    std::vector<SplitModeResult> results;
    bool allPass = true;
    for (const std::string& s : schemes) {
        for (const std::string& m : modes) {
            SplitModeResult r = runSplitMode(root, kernel, reportDir, s, m);
            results.push_back(r);
            allPass = allPass && r.pass;
        }
    }
    std::string j = "{\n  \"stage\": \"split\",\n  \"modes\": [\n";
    std::string md = "# 切分投喂一致性报告（split）\n\n"
                     "同一归档分别整卷投喂与按成员数 4/16/64 份切分、以及切点落在成员边界/成员内部的字节切点切分；"
                     "各片经同一内核处理后合并成员事件并重算视图，与整卷逐条目语义比对。\n\n"
                     "| 方案 | 切分模式 | 分片数 | 差异条目数 | 结论 |\n|---|---|--:|--:|:--:|\n";
    for (std::size_t i = 0; i < results.size(); ++i) {
        const auto& r = results[i];
        char row[256];
        std::snprintf(row, sizeof(row), "| %s | %s | %d | %ld | %s |\n",
                      r.scheme.c_str(), r.mode.c_str(), r.shards, r.totalDiff,
                      r.pass ? "PASS" : "FAIL");
        md += row;
        j += "    {\"scheme\": \"" + r.scheme + "\", \"mode\": \"" + r.mode +
             "\", \"shards\": " + std::to_string(r.shards) +
             ", \"diff_entries\": " + std::to_string(r.totalDiff) +
             ", \"pass\": " + std::string(r.pass ? "true" : "false") + "}" +
             (i + 1 < results.size() ? "," : "") + "\n";
    }
    j += "  ]\n}\n";
    writeFileText(reportDir + "/split_report.json", j);
    md += "\n**总判定**：" + std::string(allPass ? "ALL PASS（差异条目数均为 0）" : "FAIL") + "\n";
    writeFileText(reportDir + "/split_report.md", md);
    std::printf("[split] overall=%s (%zu mode runs)\n", allPass ? "PASS" : "FAIL", results.size());
    if (outResults) *outResults = results;
    return allPass;
}

// ---------------- bench 阶段 ----------------

struct BenchRow {
    std::string label;
    u32 scaleMiB = 0;
    double ratio = 0;
    int run = 0;
    double wallMs = 0;
    double kernelElapsedMs = 0;
    long rssKb = -1;
    u64 fileBytes = 0;
    long members = 0;
};

struct BenchAgg {
    std::string label;
    u32 scaleMiB = 0;
    double ratio = 0;
    u64 fileBytes = 0;
    long members = 0;
    double wallMedian = 0, wallMin = 0;
    long rssMaxKb = 0, rssMedianKb = 0;
};

bool runBench(const std::string& root, const std::string& kernel,
              const std::string& reportDir, std::vector<BenchAgg>* outAgg = nullptr) {
    ensureDir(reportDir + "/bench");
    std::vector<BenchRow> rows;
    std::vector<std::string> labels = listSubdirs(root + "/perf");
    const int repeats = 3;
    for (const std::string& label : labels) {
        std::string pdir = root + "/perf/" + label;
        if (!std::filesystem::exists(pdir + "/archive.buoyarc")) continue;
        std::string meta = std::filesystem::exists(pdir + "/perf_meta.json") ?
                           readFileText(pdir + "/perf_meta.json") : "";
        u32 scale = static_cast<u32>(jsonLong(meta, "scale_mib", 0));
        double ratio = jsonDouble(meta, "ratio", 0);
        u64 fbytes = fileSizeBytes(pdir + "/archive.buoyarc");
        long members = jsonLong(meta, "members", 0);
        for (int r = 0; r < repeats; ++r) {
            std::string outDir = reportDir + "/bench/" + label + "/run_" + std::to_string(r);
            std::string logp = reportDir + "/bench/" + label + "/run_" + std::to_string(r) + ".log";
            ProcResult pr = runKernel(kernel, "process", pdir + "/archive.buoyarc", outDir, logp,
                                       true, true); // 基准轮：轻量账目，控制内存/磁盘
            KernelStats ks = readKernelSummary(outDir);
            BenchRow row;
            row.label = label; row.scaleMiB = scale; row.ratio = ratio; row.run = r;
            row.wallMs = pr.wallMs; row.kernelElapsedMs = ks.elapsedMs;
            row.rssKb = ks.rssKb; row.fileBytes = fbytes; row.members = members;
            rows.push_back(row);
            std::printf("[bench] %-12s run=%d wall=%.0f ms kernel=%.0f ms rss=%ld KB status=%d\n",
                        label.c_str(), r, row.wallMs, row.kernelElapsedMs, row.rssKb, pr.status);
        }
    }

    // 长表
    {
        std::string csv = "label,scale_mib,ratio,run,wall_ms,kernel_elapsed_ms,rss_kb,file_bytes,members\n";
        for (const auto& r : rows) {
            char line[512];
            std::snprintf(line, sizeof(line), "%s,%u,%.2f,%d,%.3f,%.3f,%ld,%llu,%ld\n",
                          r.label.c_str(), r.scaleMiB, r.ratio, r.run, r.wallMs,
                          r.kernelElapsedMs, r.rssKb,
                          static_cast<unsigned long long>(r.fileBytes), r.members);
            csv += line;
        }
        writeFileText(reportDir + "/perf_runs.csv", csv);
    }

    std::map<std::string, std::vector<BenchRow>> byLabel;
    for (const auto& r : rows) byLabel[r.label].push_back(r);
    std::vector<BenchAgg> aggs;
    {
        std::string csv = "label,scale_mib,ratio,file_bytes,members,wall_median_ms,"
                          "wall_min_ms,rss_max_kb,rss_median_kb\n";
        for (auto& kv : byLabel) {
            BenchAgg a;
            a.label = kv.first;
            std::vector<double> walls, rss;
            for (const auto& r : kv.second) {
                a.scaleMiB = r.scaleMiB; a.ratio = r.ratio; a.fileBytes = r.fileBytes; a.members = r.members;
                walls.push_back(r.wallMs);
                if (r.rssKb > 0) rss.push_back(static_cast<double>(r.rssKb));
            }
            a.wallMedian = medianVec(walls);
            a.wallMin = walls.empty() ? 0 : *std::min_element(walls.begin(), walls.end());
            a.rssMaxKb = static_cast<long>(maxVec(rss));
            std::vector<double> rssSorted = rss;
            a.rssMedianKb = static_cast<long>(medianVec(rssSorted));
            aggs.push_back(a);
            char line[512];
            std::snprintf(line, sizeof(line), "%s,%u,%.2f,%llu,%ld,%.3f,%.3f,%ld,%ld\n",
                          a.label.c_str(), a.scaleMiB, a.ratio,
                          static_cast<unsigned long long>(a.fileBytes), a.members,
                          a.wallMedian, a.wallMin, a.rssMaxKb, a.rssMedianKb);
            csv += line;
        }
        writeFileText(reportDir + "/perf_summary.csv", csv);
    }
    if (outAgg) *outAgg = aggs;

    auto findAgg = [&](const std::string& l) -> const BenchAgg* {
        for (const auto& a : aggs) if (a.label == l) return &a;
        return nullptr;
    };
    const BenchAgg* w0 = findAgg("s200_r0");
    const BenchAgg* w20 = findAgg("s200_r20");
    const BenchAgg* w50 = findAgg("s200_r50");
    bool gatesOk = false;
    std::string gateJson, gateMd;
    if (w0 && w20 && w50) {
        double ratio20 = w20->wallMedian / w0->wallMedian;
        double ratio50 = w50->wallMedian / w0->wallMedian;
        const long RSS_LIMIT_KB = 1024L * 1024L; // 1 GiB
        double rssGrowth50 = static_cast<double>(w50->rssMaxKb) / std::max<long>(1, w20->rssMaxKb);
        bool g4time = ratio20 <= 1.8;
        bool g4rss = w20->rssMaxKb <= RSS_LIMIT_KB;
        bool g8time50 = ratio50 <= 1.8;
        bool g8rssGrowth = rssGrowth50 <= 1.25;
        bool g8rssAbs = w50->rssMaxKb <= RSS_LIMIT_KB;
        gatesOk = g4time && g4rss && g8time50 && g8rssGrowth && g8rssAbs;
        char j[1024];
        std::snprintf(j, sizeof(j),
                      "{\n  \"stage\": \"bench\",\n"
                      "  \"scale_mib\": 200,\n"
                      "  \"wall_median_ms\": {\"r0\": %.3f, \"r20\": %.3f, \"r50\": %.3f},\n"
                      "  \"rss_max_kb\": {\"r0\": %ld, \"r20\": %ld, \"r50\": %ld},\n"
                      "  \"time_ratio_bad20_vs_well\": %.4f,\n"
                      "  \"time_ratio_bad50_vs_well\": %.4f,\n"
                      "  \"rss_growth_50_vs_20\": %.4f,\n"
                      "  \"rss_limit_kb\": %ld,\n"
                      "  \"gate_req4_time_le_1_8\": %s,\n"
                      "  \"gate_req4_rss_le_1gib\": %s,\n"
                      "  \"gate_req8_time50_le_1_8\": %s,\n"
                      "  \"gate_req8_rss_growth_le_1_25\": %s,\n"
                      "  \"gate_req8_rss_abs_le_1gib\": %s,\n"
                      "  \"overall\": %s\n}\n",
                      w0->wallMedian, w20->wallMedian, w50->wallMedian,
                      w0->rssMaxKb, w20->rssMaxKb, w50->rssMaxKb,
                      ratio20, ratio50, rssGrowth50, RSS_LIMIT_KB,
                      g4time ? "true" : "false", g4rss ? "true" : "false",
                      g8time50 ? "true" : "false", g8rssGrowth ? "true" : "false",
                      g8rssAbs ? "true" : "false", gatesOk ? "true" : "false");
        gateJson = j;
        char md[1200];
        std::snprintf(md, sizeof(md),
                      "# 性能对照报告（bench）\n\n"
                      "每档运行 3 轮，耗时取中位数（measure 端到端墙钟，含进程启动），"
                      "峰值 RSS 取内核 `/proc/self/status` VmHWM 的最大值。\n\n"
                      "| 归档 | 规模 MiB | 畸形占比 | 成员数 | 文件 MB | 耗时中位 ms | 耗时最小 ms | 峰值 RSS KB |\n"
                      "|---|--:|--:|--:|--:|--:|--:|--:|\n");
        gateMd = md;
        for (const auto& a : aggs) {
            char row[320];
            std::snprintf(row, sizeof(row), "| %s | %u | %.0f%% | %ld | %.1f | %.1f | %.1f | %ld |\n",
                          a.label.c_str(), a.scaleMiB, a.ratio * 100, a.members,
                          a.fileBytes / 1048576.0, a.wallMedian, a.wallMin, a.rssMaxKb);
            gateMd += row;
        }
        char g[900];
        std::snprintf(g, sizeof(g),
                      "\n**门槛（200 MiB 档，同一轮运行同时成立）**\n\n"
                      "- 需求4 耗时倍数 bad20/well = %.3f（≤1.8）→ %s\n"
                      "- 需求4 峰值 RSS bad20 = %ld KB（≤ %ld KB / 1 GiB）→ %s\n"
                      "- 需求8 耗时倍数 bad50/well = %.3f（≤1.8）→ %s\n"
                      "- 需求8 峰值 RSS 增幅 bad50/bad20 = %.3f（≤1.25）→ %s\n"
                      "- 需求8 峰值 RSS bad50 = %ld KB（≤1 GiB）→ %s\n\n"
                      "**总判定**：%s\n",
                      ratio20, g4time ? "PASS" : "FAIL",
                      w20->rssMaxKb, RSS_LIMIT_KB, g4rss ? "PASS" : "FAIL",
                      ratio50, g8time50 ? "PASS" : "FAIL",
                      rssGrowth50, g8rssGrowth ? "PASS" : "FAIL",
                      w50->rssMaxKb, g8rssAbs ? "PASS" : "FAIL",
                      gatesOk ? "ALL PASS" : "FAIL");
        gateMd += g;
        std::printf("[bench] ratio20=%.3f ratio50=%.3f rssGrowth=%.3f rss20=%ldKB rss50=%ldKB -> %s\n",
                    ratio20, ratio50, rssGrowth50, w20->rssMaxKb, w50->rssMaxKb,
                    gatesOk ? "PASS" : "FAIL");
    } else {
        gateJson = "{\"stage\":\"bench\",\"overall\":false,\"error\":\"missing s200 r0/r20/r50\"}\n";
        gateMd = "# 性能对照报告（bench）\n\n缺少 s200_r0/s200_r20/s200_r50 归档。\n";
        gatesOk = false;
        std::printf("[bench] missing s200 perf archives\n");
    }
    writeFileText(reportDir + "/perf_gates.json", gateJson);
    writeFileText(reportDir + "/perf_report.md", gateMd);
    writeFileText(reportDir + "/perf_summary.md", gateMd);
    return gatesOk;
}

// ---------------- all / 入口 ----------------

struct CommonOpts {
    std::string root = "out/campaign";
    std::string kernel = "build/buoy-kernel";
    std::string report = "out/reports";
    std::string envFile;
};

CommonOpts parseCommon(int argc, char** argv, int& idx) {
    CommonOpts o;
    for (int i = idx; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&]() -> std::string { return (i + 1 < argc) ? argv[++i] : ""; };
        if (a == "--root") o.root = next();
        else if (a == "--kernel") o.kernel = next();
        else if (a == "--report") o.report = next();
        else if (a == "--env") o.envFile = next();
    }
    idx = argc;
    return o;
}

int cmdAll(int argc, char** argv) {
    int idx = 2;
    CommonOpts o = parseCommon(argc, argv, idx);
    std::printf("[measure] root=%s kernel=%s report=%s\n", o.root.c_str(), o.kernel.c_str(), o.report.c_str());
    std::vector<SchemeVerify> svs;
    bool okV = runVerify(o.root, o.kernel, o.report, &svs);
    std::vector<std::string> splitSchemes = {"r20_run2", "r50_run6"};
    bool okS = runSplit(o.root, o.kernel, o.report, splitSchemes);
    std::vector<BenchAgg> aggs;
    bool okB = runBench(o.root, o.kernel, o.report, &aggs);
    bool allOk = okV && okS && okB;

    std::string md = "# 浮标遥测归档任务 · 端到端验收报告\n\n";
    md += "本报告由 `buoy-measure all` 对固定种子生成的归档卷、独立真值与处理内核自动比对产生；"
          "全部代码仅使用 C++17 标准库。\n\n";
    if (!o.envFile.empty() && std::filesystem::exists(o.envFile)) {
        md += "## 运行环境\n\n```\n" + readFileText(o.envFile) + "```\n\n";
    }
    md += "## 门槛总览\n\n";
    md += "- 需求1 逐时段字段与逐成员真值完全一致、良构成员无连带丢失：" +
          std::string(okV ? "PASS" : "FAIL") + "（详见 `gate_report.md`）\n";
    md += "- 需求2 越界引用定位 ≥98% 且本地覆写合法引用零误判：" +
          std::string(okV ? "PASS" : "FAIL") + "\n";
    md += "- 需求3 20%/连续2 → 50%/连续6 恢复起点一致率 ≥95% 且降幅 ≤3pp：" +
          std::string(okV ? "PASS" : "FAIL") + "\n";
    md += "- 需求5 整卷与 4/16/64 成员切分及边界/内部切点切分逐条一致：" +
          std::string(okS ? "PASS" : "FAIL") + "（详见 `split_report.md`）\n";
    md += "- 需求4/8 200MiB 耗时倍数 ≤1.8、峰值 RSS ≤1GiB、50% 相对 20% RSS 增幅 ≤25%：" +
          std::string(okB ? "PASS" : "FAIL") + "（详见 `perf_report.md`）\n\n";
    md += "## 产物索引\n\n";
    md += "- 逐方案账目（持久账户）：`" + o.root + "/accounts/<scheme>/`（records/ledger/ref_violations/slot_ledger/intervals/action_list/recovery_runs/ledger.jsonl）\n";
    md += "- 正确性闸门：`gate_report.json` / `gate_report.md`\n";
    md += "- 切分一致性：`split_report.json` / `split_report.md` 与 `split/<scheme>/<mode>/`\n";
    md += "- 性能对照：`perf_summary.csv` / `perf_runs.csv` / `perf_gates.json` / `perf_report.md`\n";
    md += "- 归档与真值：`" + o.root + "/schemes/` 与 `" + o.root + "/perf/`（固定种子 "
          "20261209，见 `campaign_manifest.json`）\n\n";
    md += "## 最终判定\n\n**" + std::string(allOk ? "ALL GATES PASS" : "SOME GATES FAILED") + "**\n";
    writeFileText(o.report + "/VERIFICATION_REPORT.md", md);
    writeFileText(o.report + "/gate_results.json",
                  std::string("{\"verify\":") + (okV ? "true" : "false") +
                  ",\"split\":" + (okS ? "true" : "false") +
                  ",\"bench\":" + (okB ? "true" : "false") +
                  ",\"overall\":" + (allOk ? "true" : "false") + "}\n");
    std::printf("[measure] ALL=%s (verify=%d split=%d bench=%d)\n",
                allOk ? "PASS" : "FAIL", okV, okS, okB);
    std::printf("[measure] report: %s/VERIFICATION_REPORT.md\n", o.report.c_str());
    return allOk ? 0 : 1;
}

int cmdVerifyOnly(int argc, char** argv) { int idx = 2; CommonOpts o = parseCommon(argc, argv, idx); return runVerify(o.root, o.kernel, o.report) ? 0 : 1; }
int cmdSplitOnly(int argc, char** argv) {
    int idx = 2; CommonOpts o = parseCommon(argc, argv, idx);
    std::vector<std::string> schemes = {"r20_run2", "r50_run6"};
    for (int i = 2; i < argc; ++i) {
        if (std::string(argv[i]) == "--scheme" && i + 1 < argc) schemes.push_back(argv[++i]);
    }
    return runSplit(o.root, o.kernel, o.report, schemes) ? 0 : 1;
}
int cmdBenchOnly(int argc, char** argv) { int idx = 2; CommonOpts o = parseCommon(argc, argv, idx); return runBench(o.root, o.kernel, o.report) ? 0 : 1; }

void usage() {
    std::printf("buoy-measure <verify|split|bench|all> --root DIR --kernel BIN --report DIR [--env FILE]\n");
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) { usage(); return 0; }
        std::string cmd = argv[1];
        if (cmd == "all") return cmdAll(argc, argv);
        if (cmd == "verify") return cmdVerifyOnly(argc, argv);
        if (cmd == "split") return cmdSplitOnly(argc, argv);
        if (cmd == "bench") return cmdBenchOnly(argc, argv);
        usage();
        return 2;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[measure] fatal: %s\n", e.what());
        return 1;
    }
}
