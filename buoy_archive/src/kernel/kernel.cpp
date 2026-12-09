// buoy-kernel：遥测归档处理内核（纯 C++ 标准库，流式逐成员，常驻内存与卷大小无关）
//   process   --archive A.buoyarc --outdir DIR   解析整卷/分片卷并写出全部账目
//   aggregate --events events.csv --outdir DIR   从合并后的成员事件重算聚合视图
#include "core/trust.hpp"

using namespace ba;

namespace {

struct Args {
    std::string archive;
    std::string events;
    std::string outdir;
    bool quiet = false;
    bool light = false;
};

bool parseArgs(int argc, char** argv, Args& a) {
    for (int i = 1; i < argc; ++i) {
        std::string k = argv[i];
        auto need = [&]() -> std::string {
            if (i + 1 >= argc) return "";
            return argv[++i];
        };
        if (k == "--archive") a.archive = need();
        else if (k == "--events") a.events = need();
        else if (k == "--outdir") a.outdir = need();
        else if (k == "--quiet") a.quiet = true;
        else if (k == "--light") a.light = true;
        else if (k == "-h" || k == "--help") return false;
        else {
            std::fprintf(stderr, "[kernel] unknown argument: %s\n", k.c_str());
            return false;
        }
    }
    return !a.outdir.empty() && (!a.archive.empty() || !a.events.empty());
}

void writeSummary(const std::string& outdir, const std::string& mode,
                  const std::string& input, u32 seed, u64 fileBytes,
                  u32 memberCount, u32 okCount, u32 dictCount, u32 rejectCount,
                  u32 refTotal, u32 oobTotal, double elapsedMs) {
    long rssKb = peakRssKb();
    char buf[1024];
    std::snprintf(buf, sizeof(buf),
                  "{\n"
                  "  \"tool\": \"buoy-kernel\",\n"
                  "  \"mode\": \"%s\",\n"
                  "  \"input\": \"%s\",\n"
                  "  \"seed\": %u,\n"
                  "  \"file_bytes\": %llu,\n"
                  "  \"member_count\": %u,\n"
                  "  \"status_ok\": %u,\n"
                  "  \"status_retransmit_dict\": %u,\n"
                  "  \"status_rejected\": %u,\n"
                  "  \"ref_total\": %u,\n"
                  "  \"oob_ref_total\": %u,\n"
                  "  \"elapsed_ms\": %.3f,\n"
                  "  \"peak_rss_kb\": %ld\n"
                  "}\n",
                  mode.c_str(), jsonEscape(input).c_str(), seed,
                  static_cast<unsigned long long>(fileBytes), memberCount,
                  okCount, dictCount, rejectCount, refTotal, oobTotal,
                  elapsedMs, rssKb);
    writeFileText(outdir + "/summary.json", buf);
    std::printf("[kernel] mode=%s members=%u ok=%u retransmit_dict=%u rejected=%u "
                "refs=%u oob=%u elapsed_ms=%.1f rss_kb=%ld\n",
                mode.c_str(), memberCount, okCount, dictCount, rejectCount,
                refTotal, oobTotal, elapsedMs, rssKb);
}

int cmdProcess(const Args& a) {
    double t0 = nowMs();
    VolumeReader reader;
    if (!reader.open(a.archive)) {
        std::fprintf(stderr, "[kernel] cannot open archive: %s\n", a.archive.c_str());
        return 1;
    }
    const VolumeInfo& info = reader.info();
    std::vector<MemberEvent> events;
    events.reserve(info.dir.size());

    u32 okCount = 0, dictCount = 0, rejectCount = 0;
    u32 refTotal = 0, oobTotal = 0;
    for (u32 dirIndex = 0; dirIndex < info.dir.size(); ++dirIndex) {
        const DirEntry& d = info.dir[dirIndex];
        std::vector<u8> frame = reader.readFrameAt(dirIndex);
        ParsedMember pm = parseMemberFrame(d, frame, info, !a.light);
        const SlotInfo* slot = nullptr;
        auto sit = info.slotMap.find(d.slotId);
        if (sit != info.slotMap.end()) slot = sit->second;
        MemberEvent e = makeEventFromParsed(d, slot, pm);
        refTotal += e.refCount;
        oobTotal += e.oobCount;
        if (e.status == ST_OK) ++okCount;
        else if (e.status == ST_RETRANS_DICT) ++dictCount;
        else ++rejectCount;
        events.push_back(std::move(e));
    }

    ensureDir(a.outdir);
    writeViews(events, a.outdir, !a.light);
    double elapsed = nowMs() - t0;
    writeSummary(a.outdir, "process", a.archive, info.seed, reader.fileSize(),
                  static_cast<u32>(events.size()), okCount, dictCount, rejectCount,
                  refTotal, oobTotal, elapsed);
    if (!a.quiet) std::printf("[kernel] accounts written to %s (%s)\n", a.outdir.c_str(),
                              a.light ? "light" : "full");
    return 0;
}

int cmdAggregate(const Args& a) {
    double t0 = nowMs();
    std::vector<MemberEvent> events = loadEventsCsv(a.events);
    u32 okCount = 0, dictCount = 0, rejectCount = 0;
    u32 refTotal = 0, oobTotal = 0;
    for (const MemberEvent& e : events) {
        refTotal += e.refCount;
        oobTotal += e.oobCount;
        if (e.status == ST_OK) ++okCount;
        else if (e.status == ST_RETRANS_DICT) ++dictCount;
        else ++rejectCount;
    }
    ensureDir(a.outdir);
    writeViews(events, a.outdir);
    double elapsed = nowMs() - t0;
    writeSummary(a.outdir, "aggregate", a.events, 0, 0,
                  static_cast<u32>(events.size()), okCount, dictCount, rejectCount,
                  refTotal, oobTotal, elapsed);
    if (!a.quiet) std::printf("[kernel] aggregated %zu events -> %s\n",
                              events.size(), a.outdir.c_str());
    return 0;
}

void usage() {
    std::printf("buoy-kernel [process|aggregate] [options]\n");
    std::printf("  process   --archive A.buoyarc --outdir DIR [--quiet] [--light]\n");
    std::printf("  aggregate --events events.csv --outdir DIR [--quiet]\n");
}

} // namespace

int main(int argc, char** argv) {
    try {
        std::string cmd = argc >= 2 ? argv[1] : "";
        // 允许直接把 process 作为默认（无命令字时按 process 解析剩余参数）
        int base = 1;
        if (cmd == "process" || cmd == "aggregate") base = 2;
        Args a;
        int fakeArgc = argc - (base - 1);
        char** fakeArgv = argv + (base - 1);
        if (!parseArgs(fakeArgc, fakeArgv, a)) {
            usage();
            return 2;
        }
        if (base == 2 && cmd == "aggregate") return cmdAggregate(a);
        return cmdProcess(a);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[kernel] fatal: %s\n", e.what());
        return 1;
    }
}
