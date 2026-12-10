#include "birdstream/generator.hpp"

#include <array>
#include <cstdio>
#include <sstream>

#include "birdstream/protocol.hpp"

namespace birdstream {

namespace {

struct Rng {
  std::uint64_t state;
  explicit Rng(std::uint64_t seed) : state(seed ? seed : 1) {}
  std::uint64_t next() {
    state ^= state << 13;
    state ^= state >> 7;
    state ^= state << 17;
    return state;
  }
  std::size_t pick(std::size_t count) { return static_cast<std::size_t>(next() % count); }
  bool chance(unsigned percent) { return next() % 100 < percent; }
};

const std::array<const char*, 10> kSpecies = {
    "黑脸琵鹭", "东方白鹳", "卷羽鹈鹕", "中华秋沙鸭", "白头鹤",
    "黑嘴鸥", "遗鸥", "黄嘴白鹭", "小青脚鹬", "斑尾塍鹬"};

const std::array<const char*, 6> kNotes = {
    "高潮位时掠过光滩\n向北约200米",
    "鸣唱包含\"警戒音\"片段\n伴有回应",
    "逆风悬停\t连续啭鸣\n录音清晰",
    "群体觅食\n成鸟3只幼鸟1只",
    "与反嘴鹬混群\n距离围栏约50米",
    "雨前活跃\n备注含反斜杠\\与竖线|测试"};

std::string escapePayload(const std::string& text) {
  std::string out;
  out.reserve(text.size() + 4);
  for (char c : text) {
    switch (c) {
      case '\n': out += R"(\n)"; break;
      case '\t': out += R"(\t)"; break;
      case '"': out += R"(\")"; break;
      case '\\': out += R"(\\)"; break;
      case '|': out += R"(\|)"; break;
      default: out.push_back(c);
    }
  }
  return out;
}

void appendParam(std::string& out, const std::string& id,
                 const std::string& name, const std::string& value) {
  std::string escaped = escapePayload(value);
  // CRC 覆盖反转义后的真实 payload（即 value 本身），与解析内核口径一致。
  std::uint16_t checksum = crc16Ccitt(value.data(), value.size());
  char crc[8];
  std::snprintf(crc, sizeof(crc), "%04x", checksum);
  out += "P|" + id + "|" + name + "|" + crc + "|" + escaped + "\n";
}

std::string clipId(Rng& rng, int index) {
  char buffer[32];
  std::snprintf(buffer, sizeof(buffer), "CLIP-%06d-%04d", index,
                static_cast<int>(rng.next() % 10000));
  return buffer;
}

std::string confidence(Rng& rng) {
  char buffer[8];
  std::snprintf(buffer, sizeof(buffer), "0.%02d",
                static_cast<int>(50 + rng.next() % 50));
  return buffer;
}

std::string station(Rng& rng) {
  char buffer[8];
  std::snprintf(buffer, sizeof(buffer), "S%02d",
                static_cast<int>(rng.next() % 12));
  return buffer;
}

std::string callId(int index) {
  char buffer[16];
  std::snprintf(buffer, sizeof(buffer), "C%06d", index);
  return buffer;
}

void appendWellFormedCall(std::string& out, Rng& rng, int index) {
  std::string id = callId(index);
  out += "BEGIN|" + id + "\n";
  std::string species = kSpecies[rng.pick(kSpecies.size())];
  appendParam(out, id, "species", species);
  appendParam(out, id, "clip_id", clipId(rng, index));
  appendParam(out, id, "confidence", confidence(rng));
  appendParam(out, id, "station", station(rng));
  unsigned extras = rng.chance(30) ? static_cast<unsigned>(1 + rng.next() % 4) : 0;
  for (unsigned i = 0; i < extras; ++i) {
    appendParam(out, id, "note",
                std::string(kNotes[rng.pick(kNotes.size())]) + "#" +
                    std::to_string(i));
  }
  appendParam(out, id, "note", kNotes[rng.pick(kNotes.size())]);
  out += "END|" + id + "\n";
}

void appendMissingParamCall(std::string& out, Rng& rng, int index) {
  std::string id = callId(index);
  out += "BEGIN|" + id + "\n";
  appendParam(out, id, "species", kSpecies[rng.pick(kSpecies.size())]);
  appendParam(out, id, "clip_id", clipId(rng, index));
  appendParam(out, id, "confidence", confidence(rng));
  // 故意缺 station 与 note
  out += "END|" + id + "\n";
}

void appendMalformedCall(std::string& out, Rng& rng, int index) {
  std::string id = callId(index);
  out += "BEGIN|" + id + "\n";
  appendParam(out, id, "species", kSpecies[rng.pick(kSpecies.size())]);
  appendParam(out, id, "clip_id", clipId(rng, index));
  appendParam(out, id, "confidence", confidence(rng));
  appendParam(out, id, "station", station(rng));
  appendParam(out, id, "note", kNotes[rng.pick(kNotes.size())]);
  unsigned mode = static_cast<unsigned>(rng.next() % 4);
  if (mode == 0) {
    out += "P|" + id + "|species|0000|坏校验俗名\n";
  } else if (mode == 1) {
    out += "P|" + id + "|note|abcd|非法转义\\q结尾\n";
  } else if (mode == 2) {
    out += "P|" + id + "|station|abcd|S01|尾巴\n";
  } else {
    out += "P|" + id + "|confidence|abcd|0.99\n";
    out += "P|" + id + "|confidence|1234|1.72\n";
  }
  out += "END|" + id + "\n";
}

void appendEmptyCall(std::string& out, int index) {
  std::string id = callId(index);
  out += "BEGIN|" + id + "\nEND|" + id + "\n";
}

void appendImmediateCancel(std::string& out, int index) {
  std::string id = callId(index);
  out += "BEGIN|" + id + "\nCANCEL|" + id + "\n";
}

void appendCancelWithFragments(std::string& out, Rng& rng, int index) {
  std::string id = callId(index);
  out += "BEGIN|" + id + "\n";
  appendParam(out, id, "species", kSpecies[rng.pick(kSpecies.size())]);
  appendParam(out, id, "note", "取消前的跨行备注\n第二行保留");
  out += "CANCEL|" + id + "\n";
}

}  // namespace

std::string generateStream(const GenConfig& config) {
  std::string out;
  out.reserve(config.targetBytes + 4096);
  Rng rng(config.seed);
  int index = 1;

  // 主样本以正常调用为绝对主体：异常仅在固定稀疏位置注入，
  // 保证已结束调用重发率 ≤1%、缺参数退回率 ≤5%，同时覆盖全部边界。
  const std::size_t sparseEvery = 400;
  std::size_t checkpoint = sparseEvery;
  while (out.size() < config.targetBytes) {
    if (static_cast<std::size_t>(index) >= checkpoint) {
      unsigned pick = static_cast<unsigned>(
          (index / sparseEvery + static_cast<int>(config.seed)) % 6);
      if (!config.includeMalformed && pick == 0) pick = 1;
      if (!config.includeMissingParam && pick == 1) pick = 2;
      if (!config.includeEmptyCall && pick == 2) pick = 3;
      if (!config.includeCancel && (pick == 3 || pick == 4)) pick = 5;
      switch (pick) {
        case 0: appendMalformedCall(out, rng, index); break;
        case 1: appendMissingParamCall(out, rng, index); break;
        case 2: appendEmptyCall(out, index); break;
        case 3: appendImmediateCancel(out, index); break;
        case 4: appendCancelWithFragments(out, rng, index); break;
        default: appendWellFormedCall(out, rng, index); break;
      }
      checkpoint += sparseEvery;
    } else {
      appendWellFormedCall(out, rng, index);
    }
    ++index;
  }

  if (config.includeDuplicateId) {
    std::string dup = callId(index++);
    out += "BEGIN|" + dup + "\n";
    appendParam(out, dup, "species", kSpecies[0]);
    out += "BEGIN|" + dup + "\n";
    appendParam(out, dup, "clip_id", "CLIP-DUP-001");
    appendParam(out, dup, "confidence", "0.88");
    appendParam(out, dup, "station", "S07");
    appendParam(out, dup, "note", "重复开始标记测试\n第二行");
    out += "END|" + dup + "\n";
  }
  if (config.includeOrphan) {
    out += "P|C999999|note|abcd|无主片段\n";
    out += "END|C999998\n";
    out += "###全畸形片段块###\n";
    out += "BEGIN|\n";
  }
  if (config.includeTruncation) {
    std::string cut = callId(index++);
    out += "BEGIN|" + cut + "\n";
    appendParam(out, cut, "species", "黑脸琵鹭");
    appendParam(out, cut, "note", "流末尾被截断\n没有END");
  }
  return out;
}

std::string generateStressStream() {
  std::string out;
  Rng rng(0xB12D5EED);
  int index = 2000;
  for (int round = 0; round < 120; ++round) {
    appendWellFormedCall(out, rng, index++);
    switch (round % 6) {
      case 0: appendMalformedCall(out, rng, index++); break;
      case 1: appendMissingParamCall(out, rng, index++); break;
      case 2: appendEmptyCall(out, index++); break;
      case 3: appendImmediateCancel(out, index++); break;
      case 4:
        appendCancelWithFragments(out, rng, index++);
        out += "###全畸形片段块###\n";
        out += "P|C999901|species|abcd|无主片段\n";
        break;
      default:
        out += "garbled-line-no-delimiters\n";
        break;
    }
    appendWellFormedCall(out, rng, index++);
  }
  return out;
}

std::string generateEdgeStream() {
  std::string out;
  Rng rng(777);
  int index = 100;

  appendEmptyCall(out, index++);
  appendImmediateCancel(out, index++);
  appendCancelWithFragments(out, rng, index++);

  appendWellFormedCall(out, rng, index++);
  out += "###全畸形片段块###\n";
  out += "garbled-no-delimiters\n";
  appendWellFormedCall(out, rng, index++);

  std::string dup = callId(index++);
  out += "BEGIN|" + dup + "\n";
  out += "BEGIN|" + dup + "\n";
  appendParam(out, dup, "species", "卷羽鹈鹕");
  appendParam(out, dup, "clip_id", "CLIP-EDGE-1");
  appendParam(out, dup, "confidence", "0.66");
  appendParam(out, dup, "station", "S03");
  appendParam(out, dup, "note", "转义引号\"与竖线|以及\n跨行");
  out += "END|" + dup + "\n";

  out += "CANCEL|C888888\n";
  out += "P|C888887|species|abcd|东方白鹳\n";

  std::string cut = callId(index++);
  out += "BEGIN|" + cut + "\n";
  appendParam(out, cut, "species", "白头鹤");
  appendParam(out, cut, "note", "最后的截断调用");

  std::string rich = callId(index++);
  out += "BEGIN|" + rich + "\n";
  appendParam(out, rich, "species", "中华秋沙鸭");
  appendParam(out, rich, "clip_id", "CLIP-RICH-9");
  appendParam(out, rich, "confidence", "0.91");
  appendParam(out, rich, "station", "S11");
  appendParam(out, rich, "note", "第一行\n第二行含\"引号\"\t制表\\反斜杠");
  out += "END|" + rich + "\n";
  return out;
}

}  // namespace birdstream
