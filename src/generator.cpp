#include "brm/generator.hpp"

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "brm/json_writer.hpp"
#include "brm/xml_text.hpp"

namespace brm {

namespace {

const std::vector<std::string> kBirds = {
    "白头鹎", "麻雀", "珠颈斑鸠", "红嘴蓝鹊", "普通翠鸟", "中华攀雀",
    "震旦鸦雀", "黄喉鹀", "北红尾鸲", "戴胜", "夜鹭", "黑脸噪鹛",
    "白头翁", "棕背伯劳", "喜鹊", "大山雀"
};

const std::vector<std::string> kSymbols = {
    "♂", "♀", "℃", "±", "×", "→", "·", "——", "①", "②", "③",
    "★", "△", "○", "≈", "≤", "🪶", "🐦"
};

const std::vector<std::string> kObservations = {
    "晨雾未散，网场北侧灌丛有连续鸣叫，环志编号读取清晰。",
    "芦苇缘发现取食痕迹，羽毛与粪便样本已按班次封存。",
    "西北风二级，气温偏低，活跃时段较平日后移约二十分钟。",
    "网具检查无破损，补挂网衣后继续按原 effort 窗口观测。",
    "鸟种中文名与奇异符号在同一自由文本中记录，未做归一化。",
    "重捕个体状态良好，体重与翅长数据已写入观测努力量台账。",
    "岸边扰动较多，本轮有效网时略有减少，已在备注中说明。",
    "日落前出现集群飞行，记录方向、数量与天气符号。"
};

std::string escapeXmlText(std::string_view text) {
    std::string out;
    out.reserve(text.size() + 16);
    for (char c : text) {
        switch (c) {
            case '&': out += "&amp;"; break;
            case '<': out += "&lt;"; break;
            case '>': out += "&gt;"; break;
            default: out.push_back(c);
        }
    }
    return out;
}

std::string cdataSection(std::string_view content) {
    return "<![CDATA[" + std::string(content) + "]]>";
}

std::string commentSection(std::string_view content) {
    return "<!-- " + std::string(content) + " -->";
}

std::string processingInstruction() {
    return "<?audit source=\"field-station\" version=\"1.0\"?>";
}

std::string inlineSpecies(std::string_view bird) {
    return "<inline-species code=\"BIRD-" + std::to_string(
               static_cast<unsigned long long>(bird.size())) + "\">" +
           std::string(bird) + "</inline-species>";
}

std::string repeatText(std::string_view token, int count) {
    std::string result;
    for (int i = 0; i < count; ++i) result += token;
    return result;
}

std::string paddedNumber(std::uint64_t value, int width) {
    std::ostringstream out;
    out << std::setw(width) << std::setfill('0') << value;
    return out.str();
}

void writeRecordOpen(std::ofstream& out, const std::string& id,
                     const std::string& station, std::uint64_t index,
                     std::mt19937_64& rng) {
    const std::string& bird = kBirds[index % kBirds.size()];
    int net_hours = 3 + static_cast<int>(rng() % 24);
    int net_count = 1 + static_cast<int>(rng() % 18);
    int observers = 1 + static_cast<int>(rng() % 4);
    out << "<record id=\"" << id << "\" station=\"" << station
        << "\" observed-at=\"2026-12-11T" << paddedNumber(6 + index % 12, 2)
        << ':' << paddedNumber(index % 60, 2) << ":00+08:00\">\n";
    out << "  <ringing>\n";
    out << "    <ring-number>HB-" << paddedNumber(index + 1, 8)
        << "</ring-number>\n";
    out << "    <individual code=\"IND-" << paddedNumber(index + 1, 6)
        << "\">" << bird << "</individual>\n";
    out << "    <species code=\"SP-" << paddedNumber(index % kBirds.size() + 1, 3)
        << "\">" << bird << "</species>\n";
    out << "  </ringing>\n";
    out << "  <effort net-hours=\"" << net_hours << "\" net-count=\""
        << net_count << "\" observers=\"" << observers << "\"/>\n";
    out << "  <description>";
}

void writeRecordClose(std::ofstream& out) {
    out << "</description>\n</record>\n";
}

void appendLoadPadding(std::string& description, std::mt19937_64& rng,
                       std::size_t target_bytes) {
    while (description.size() < target_bytes) {
        const std::string& observation = kObservations[rng() % kObservations.size()];
        const std::string& bird = kBirds[rng() % kBirds.size()];
        const std::string& symbol = kSymbols[rng() % kSymbols.size()];
        description += "\n    ";
        description += escapeXmlText(observation);
        description += ' ';
        description += escapeXmlText(bird);
        description += ' ';
        description += escapeXmlText(symbol);
        description += " 计数=" + std::to_string(rng() % 40) + "。";
    }
}

std::string buildBaseDescription(std::uint64_t index, std::mt19937_64& rng) {
    const std::string& bird = kBirds[index % kBirds.size()];
    const std::string& bird2 = kBirds[(index + 5) % kBirds.size()];
    const std::string& symbol = kSymbols[index % kSymbols.size()];
    std::string d;
    int shape = static_cast<int>(index % 12);

    switch (shape) {
        case 0: {
            d += escapeXmlText("\n  普通文本为主：" + bird + " 在灌丛间活动，");
            d += escapeXmlText("天气与符号 " + symbol + " 原样保留；实体测试 A & B <C>。");
            d += "\n\t行首制表缩进\n    第二行四空格缩进；鸟种码 &#x4E2D; 文。";
            d += escapeXmlText("\r\nCRLF 行尾在普通文本侧按 XML 语义归一。");
            break;
        }
        case 1: {
            std::string c = "CDATA 为主：<bird>" + bird +
                            "</bird> 尖括号不解析；实体字样 &amp; &lt; &#x4E2D;；";
            c += "符号 " + symbol + " 与多字节 🐦🪶；\n  CDATA 内行首空白保留。";
            d += cdataSection(c);
            break;
        }
        case 2: {
            std::string c = "CDATA 位于描述开头：" + bird2 +
                            " <mark code=\"" + symbol + "\">原始标记字样</mark> &amp;";
            d += cdataSection(c);
            d += escapeXmlText("\n  CDATA 之后的普通文本必须保留行首两空格：" +
                               bird + "，随后继续同一逻辑描述。");
            d += "\n\t制表缩进与 &#x4E2D; 字符。";
            break;
        }
        case 3: {
            d += escapeXmlText("\n  普通文本位于描述开头，行首缩进不可丢失：" + bird);
            d += escapeXmlText("；实体 &amp; 与 <tag> 已转义。\n");
            std::string c = "CDATA 位于描述末尾：" + bird2 +
                            "；<raw>x</raw> &lt; &amp; " + symbol + " 🐦";
            d += cdataSection(c);
            break;
        }
        case 4: {
            for (int k = 0; k < 4; ++k) {
                d += escapeXmlText("\n  交替普通段 " + std::to_string(k) + "：" +
                                   kBirds[(index + k) % kBirds.size()] + " " +
                                   kSymbols[(index + k) % kSymbols.size()]);
                d += cdataSection("CDATA 交替段 " + std::to_string(k) +
                                   " <x>" + kBirds[(index + 2 * k) % kBirds.size()] +
                                   "</x> &amp;");
                if (k == 1) d += commentSection("交替中的注释边界 " + std::to_string(index));
                if (k == 2) d += processingInstruction();
                if (k == 3) d += inlineSpecies(bird2);
            }
            break;
        }
        case 5:
            break;
        case 6: {
            for (int k = 0; k < 28; ++k) {
                d += escapeXmlText("\nP" + std::to_string(k) + ' ' +
                                   kBirds[(index + k) % kBirds.size()] + ' ' +
                                   kSymbols[(index + k) % kSymbols.size()]);
                d += cdataSection("C" + std::to_string(k) + " <z>" +
                                   kBirds[(index + k + 3) % kBirds.size()] +
                                   "</z> &amp; &#x4E2D;");
                if (k % 4 == 0) d += commentSection("dense comment " + std::to_string(k));
                if (k % 7 == 0) d += processingInstruction();
                if (k % 5 == 0) d += inlineSpecies(kBirds[(index + k + 1) % kBirds.size()]);
            }
            break;
        }
        case 7: {
            d += escapeXmlText("\r\n  混合长描述开始：" + bird + "，含 CRLF 与缩进。\n");
            d += cdataSection("CDATA 长段：<species>" + bird2 +
                              "</species> 保留 < > &amp; 与 " + symbol);
            d += commentSection("内联注释不得把文本裂成多条定稿事件");
            d += inlineSpecies(bird);
            d += processingInstruction();
            d += escapeXmlText("\n  中断之后的普通文本仍与前文合并，行首空白保留。");
            break;
        }
        case 8: {
            d += escapeXmlText("实体与空白专项：&lt;bird&gt; &amp; " + bird +
                               " &#x73E0;&#x:invalid?");
            d += "\n    ";
            d += escapeXmlText(kObservations[index % kObservations.size()]);
            break;
        }
        case 9: {
            d += cdataSection("仅 CDATA 形态，内含大量伪标记：<field><tag>"
                              "嵌套字样不解析</tag> &amp; 鸟种 震旦鸦雀 🐦");
            break;
        }
        case 10: {
            for (int k = 0; k < 8; ++k) {
                if (k % 2 == 0) {
                    d += cdataSection("switch cdata " + std::to_string(k) + " " +
                                      kBirds[(index + k) % kBirds.size()] + " <a>&amp;");
                } else {
                    d += escapeXmlText("\n switch plain " + std::to_string(k) +
                                       " " + kSymbols[(index + k) % kSymbols.size()] +
                                       " 行首空格");
                }
                if (k == 2) d += commentSection("PI/comment boundary");
                if (k == 5) d += inlineSpecies(bird2);
            }
            break;
        }
        default: {
            d += escapeXmlText("\n  常规多字节描述：" + bird + "、" + bird2 +
                               "；奇异符号 " + symbol + "。");
            d += cdataSection("补充 CDATA：<note>" + kObservations[index % kObservations.size()] +
                              "</note> &amp;");
            d += commentSection("班次随附注释");
            d += escapeXmlText("\n  结尾普通文本，确保 UTF-8 字符在任意字节切分后可复原。");
            break;
        }
    }

    if (shape != 5 && shape != 6) {
        std::size_t target = 3600 + static_cast<std::size_t>(rng() % 2200);
        appendLoadPadding(d, rng, target);
    } else if (shape == 6) {
        appendLoadPadding(d, rng, 5200);
    }
    return d;
}

void writeBaseCorpus(const GenerateOptions& options) {
    int count = options.record_count > 0 ? options.record_count : 2200;
    std::mt19937_64 rng(options.seed);
    std::ofstream out(options.output_path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot open output: " + options.output_path);

    out << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n";
    out << "<bird-ringing-batch batch-id=\"" << options.profile
        << "\" seed=\"" << options.seed << "\" record-count=\"" << count << "\">\n";

    for (int i = 0; i < count; ++i) {
        std::string id = "BR-20261211-" + paddedNumber(static_cast<std::uint64_t>(i + 1), 6);
        std::string station = "ST-" + paddedNumber(static_cast<std::uint64_t>(i % 24 + 1), 2);
        writeRecordOpen(out, id, station, static_cast<std::uint64_t>(i), rng);
        std::string description = buildBaseDescription(static_cast<std::uint64_t>(i), rng);
        out.write(description.data(), static_cast<std::streamsize>(description.size()));
        writeRecordClose(out);
    }
    out << "</bird-ringing-batch>\n";
    out.close();

    if (!options.manifest_path.empty()) {
        std::ofstream manifest(options.manifest_path, std::ios::trunc);
        std::uintmax_t bytes = std::filesystem::file_size(options.output_path);
        manifest << "{\n  \"profile\": " << jsonQuote(options.profile)
                 << ",\n  \"seed\": " << options.seed
                 << ",\n  \"record_count\": " << count
                 << ",\n  \"bytes\": " << bytes
                 << ",\n  \"schema\": \"bird-ringing-batch/v1\"\n}\n";
    }
}

void writeEdgeCorpus(const GenerateOptions& options) {
    std::ofstream out(options.output_path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot open output: " + options.output_path);
    out << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n";
    out << "<bird-ringing-edge batch-id=\"edge-20261211\">\n";

    auto record = [&](const std::string& id, const std::string& description) {
        out << "  <record id=\"" << id << "\" station=\"ST-EDGE\">\n";
        out << "    <ringing><ring-number>EDGE-" << id << "</ring-number></ringing>\n";
        out << "    <effort net-hours=\"6\"/>\n";
        out << "    <description>" << description << "</description>\n";
        out << "  </record>\n";
    };

    record("EDGE-001", cdataSection("仅一个 CDATA 段：白头鹎 <x> &amp; &lt; 珠颈斑鸠 ★🐦"));
    record("EDGE-002", escapeXmlText("\n  仅普通文本：行首两空格\n\t制表缩进\n    四空格；实体 A & B <C> &#x4E2D;。\r\nCRLF。"));
    record("EDGE-003", cdataSection("CDATA 位于描述开头：红嘴蓝鹊 <raw>&amp;</raw>") +
                        commentSection("CDATA 后仅注释"));
    record("EDGE-004", escapeXmlText("\n  普通文本在前，行首缩进。") +
                        cdataSection("CDATA 位于描述末尾：普通翠鸟 🐦 <tail>&amp;"));
    record("EDGE-005", escapeXmlText("普通一 ") + cdataSection("CDATA 一") +
                        escapeXmlText(" 普通二 ") + cdataSection("CDATA 二 震旦鸦雀"));
    record("EDGE-006", "");
    record("EDGE-007", escapeXmlText("注释前连续文本 白头鹎") +
                        commentSection("注释边界 跨块") +
                        processingInstruction() +
                        inlineSpecies("麻雀") +
                        escapeXmlText(" 注释、PI、内联元素后的连续文本，仍合并为一条。"));
    record("EDGE-008", escapeXmlText("多字节字符位于末尾：中华攀雀 🪶 普通翠鸟🐦"));
    record("EDGE-009", "\n    \n\t\n  \t  纯空白与换行保留  \n");
    record("EDGE-010", cdataSection("奇异符号：♂♀℃±×→·——①★△○≈≤ 🐦；实体字样 &amp; &#x4E2D; <tag/>"));
    record("EDGE-011", escapeXmlText("内联多元素：") + inlineSpecies("白头鹎") +
                        "<mark sex=\"♀\">♀</mark>" + inlineSpecies("黄喉鹀") +
                        escapeXmlText(" 结束。"));
    record("EDGE-012", escapeXmlText("相邻无分隔：前缀") + cdataSection("CDATA") +
                        escapeXmlText("后缀，行首没有空白也必须原样拼接。"));
    record("EDGE-013", commentSection("长注释边界：" + repeatText("鸟", 240) + " end"));
    record("EDGE-014", processingInstruction() + escapeXmlText("PI 前后文本"));
    record("EDGE-015", commentSection("CDATA 与注释边界切分探针：" +
                                      repeatText("环", 180)) +
                        cdataSection("跨块 CDATA 标记探针：白头鹎 🐦 <x>&amp;"));
    record("EDGE-016", escapeXmlText("首段\n  缩进") + cdataSection("C1") +
                        commentSection("c") + processingInstruction() +
                        inlineSpecies("戴胜") + cdataSection("C2") +
                        escapeXmlText("\n末段\t缩进"));

    out << "</bird-ringing-edge>\n";
    out.close();

    if (!options.manifest_path.empty()) {
        std::ofstream manifest(options.manifest_path, std::ios::trunc);
        manifest << "{\"profile\":\"edge\",\"record_count\":16,\"bytes\":"
                 << std::filesystem::file_size(options.output_path) << "}\n";
    }
}

void writeFaultCorpus(const GenerateOptions& options) {
    std::ofstream out(options.output_path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot open output: " + options.output_path);
    out << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n";
    out << "<bird-ringing-faults batch-id=\"faults-20261211\">\n";

    auto legal_record = [&](const std::string& id, int sequence) {
        std::string bird = kBirds[sequence % kBirds.size()];
        out << "  <record id=\"" << id << "\" station=\"ST-LEGAL-"
            << paddedNumber(static_cast<std::uint64_t>(sequence), 2) << "\">\n";
        out << "    <ringing><ring-number>LEG-" << paddedNumber(sequence, 6)
            << "</ring-number></ringing>\n";
        out << "    <effort net-hours=\"" << 4 + sequence % 10 << "\"/>\n";
        out << "    <description>\n  合法记录 " << id << "：" << bird
            << "，行首缩进与实体 A &amp; B &lt;x&gt; 保持。\n"
            << cdataSection("合法 CDATA " + bird + " <ok>&amp;")
            << "\n  CDATA 后普通文本，不应被故障牵连。\n    </description>\n";
        out << "  </record>\n";
    };

    legal_record("LEGAL-001", 1);

    out << "  <record id=\"FAULT-PENDING\" station=\"ST-FAULT-01\">\n"
           "    <effort net-hours=\"5\"/>\n"
           "    <description>该记录描述含【待补】鸟种照片，需要观测点补发清晰图片与坐标。</description>\n"
           "  </record>\n";
    legal_record("LEGAL-002", 2);

    out << "  <record id=\"FAULT-MISMATCH\" station=\"ST-FAULT-02\">\n"
           "    <effort net-hours=\"7\"/>\n"
           "    <description>前文普通文本白头鹎</mismatched-end>后文普通文本珠颈斑鸠</description>\n"
           "  </record>\n";
    legal_record("LEGAL-003", 3);

    out << "  <record id=\"FAULT-DESC-UNCLOSED\" station=\"ST-FAULT-03\">\n"
           "    <effort net-hours=\"6\"/>\n"
           "    <description>描述元素未闭合，包含多字节鸟种 红嘴蓝鹊，随后直接出现记录结束标签。\n"
           "  </record>\n";
    legal_record("LEGAL-004", 4);

    out << "  <record id=\"FAULT-CDATA-UNCLOSED\" station=\"ST-FAULT-04\">\n"
           "    <effort net-hours=\"8\"/>\n"
           "    <description>CDATA 前文本\n"
           "    <![CDATA[缺少结束标记的 CDATA，内含 <bird>白头鹎</bird> &amp; 与 🐦\n"
           "    </description>\n"
           "  </record>\n";
    legal_record("LEGAL-005", 5);

    std::string control_description = "非法控制字符记录 普通翠鸟 ";
    control_description.push_back('\x01');
    control_description += " 后续文本";
    out << "  <record id=\"FAULT-CONTROL\" station=\"ST-FAULT-05\">\n"
           "    <effort net-hours=\"4\"/>\n"
           "    <description>" << escapeXmlText(control_description) << "</description>\n"
           "  </record>\n";
    legal_record("LEGAL-006", 6);

    out << "  <record id=\"FAULT-ENTITY\" station=\"ST-FAULT-06\">\n"
           "    <effort net-hours=\"3\"/>\n"
           "    <description>实体引用非法：&not_a_real_xml_entity; 鸟种 麻雀。</description>\n"
           "  </record>\n";
    legal_record("LEGAL-007", 7);

    out << "  <record id=\"FAULT-TAIL-UNCLOSED\" station=\"ST-FAULT-07\">\n"
           "    <effort net-hours=\"9\"/>\n"
           "    <description>尾部最后一条记录被截断：中华攀雀 🪶，描述尚未闭合，也没有记录结束标签";
    out.close();

    if (!options.manifest_path.empty()) {
        std::ofstream manifest(options.manifest_path, std::ios::trunc);
        manifest << "{\n  \"profile\":\"faults\",\n"
                 << "  \"bytes\":" << std::filesystem::file_size(options.output_path) << ",\n"
                 << "  \"faults\":[\n"
                 << "    {\"id\":\"FAULT-PENDING\",\"status\":\"RESEND\",\"reason_code\":\"E_DESCRIPTION_PENDING_MARKER\"},\n"
                 << "    {\"id\":\"FAULT-MISMATCH\",\"status\":\"REJECT\",\"reason_code\":\"E_END_TAG_MISMATCH\"},\n"
                 << "    {\"id\":\"FAULT-DESC-UNCLOSED\",\"status\":\"RESEND\",\"reason_code\":\"E_DESCRIPTION_UNCLOSED\"},\n"
                 << "    {\"id\":\"FAULT-CDATA-UNCLOSED\",\"status\":\"RESEND\",\"reason_code\":\"E_CDATA_UNCLOSED\"},\n"
                 << "    {\"id\":\"FAULT-CONTROL\",\"status\":\"REJECT\",\"reason_code\":\"E_ILLEGAL_XML_CHARACTER\"},\n"
                 << "    {\"id\":\"FAULT-ENTITY\",\"status\":\"REJECT\",\"reason_code\":\"E_XML_ENTITY_INVALID\"},\n"
                 << "    {\"id\":\"FAULT-TAIL-UNCLOSED\",\"status\":\"INCOMPLETE\",\"reason_code\":\"E_DESCRIPTION_UNCLOSED\"}\n"
                 << "  ],\n"
                 << "  \"legal_ids\":[\"LEGAL-001\",\"LEGAL-002\",\"LEGAL-003\",\"LEGAL-004\",\"LEGAL-005\",\"LEGAL-006\",\"LEGAL-007\"]\n"
                 << "}\n";
    }
}

} // namespace

int generateCorpus(const GenerateOptions& options) {
    std::filesystem::create_directories(
        std::filesystem::path(options.output_path).parent_path());
    if (options.profile == "edge") {
        writeEdgeCorpus(options);
    } else if (options.profile == "faults") {
        writeFaultCorpus(options);
    } else if (options.profile == "triple" || options.record_count >= 6000) {
        GenerateOptions scaled = options;
        if (scaled.record_count <= 0) scaled.record_count = 6600;
        if (scaled.manifest_path.empty()) {
            scaled.manifest_path = std::filesystem::path(options.output_path)
                                       .replace_extension(".manifest.json")
                                       .string();
        }
        writeBaseCorpus(scaled);
    } else {
        GenerateOptions base = options;
        if (base.record_count <= 0) base.record_count = 2200;
        if (base.manifest_path.empty()) {
            base.manifest_path = std::filesystem::path(options.output_path)
                                     .replace_extension(".manifest.json")
                                     .string();
        }
        writeBaseCorpus(base);
    }
    return 0;
}

} // namespace brm
