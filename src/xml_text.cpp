#include "brm/xml_text.hpp"

#include <array>
#include <cstdio>
#include <unordered_map>

namespace brm {

namespace {

bool isHexDigit(char c) {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
           (c >= 'A' && c <= 'F');
}

unsigned hexValue(char c) {
    if (c >= '0' && c <= '9') return static_cast<unsigned>(c - '0');
    if (c >= 'a' && c <= 'f') return static_cast<unsigned>(c - 'a' + 10);
    return static_cast<unsigned>(c - 'A' + 10);
}

bool validXmlCodepoint(char32_t cp) {
    return cp == 0x09 || cp == 0x0A || cp == 0x0D ||
           (cp >= 0x20 && cp <= 0xD7FF) ||
           (cp >= 0xE000 && cp <= 0xFFFD) ||
           (cp >= 0x10000 && cp <= 0x10FFFF);
}

} // namespace

std::string normalizeXmlLineEndings(std::string_view text) {
    std::string result;
    result.reserve(text.size());
    for (std::size_t i = 0; i < text.size(); ++i) {
        if (text[i] == '\r') {
            result.push_back('\n');
            if (i + 1 < text.size() && text[i + 1] == '\n') ++i;
        } else {
            result.push_back(text[i]);
        }
    }
    return result;
}

std::string encodeUtf8(char32_t codepoint) {
    std::string out;
    if (codepoint <= 0x7F) {
        out.push_back(static_cast<char>(codepoint));
    } else if (codepoint <= 0x7FF) {
        out.push_back(static_cast<char>(0xC0 | (codepoint >> 6)));
        out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
    } else if (codepoint <= 0xFFFF) {
        out.push_back(static_cast<char>(0xE0 | (codepoint >> 12)));
        out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
    } else {
        out.push_back(static_cast<char>(0xF0 | (codepoint >> 18)));
        out.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
    }
    return out;
}

std::string decodeXmlText(std::string_view text, bool* valid,
                          std::string* error) {
    static const std::unordered_map<std::string, char32_t> entities = {
        {"amp", 0x26}, {"lt", 0x3C}, {"gt", 0x3E},
        {"quot", 0x22}, {"apos", 0x27}
    };

    std::string out;
    out.reserve(text.size());
    bool ok = true;
    std::string local_error;

    for (std::size_t i = 0; i < text.size();) {
        if (text[i] != '&') {
            out.push_back(text[i]);
            ++i;
            continue;
        }

        std::size_t semi = text.find(';', i + 1);
        if (semi == std::string_view::npos || semi - i > 32) {
            ok = false;
            local_error = "unterminated XML entity";
            out.push_back(text[i]);
            ++i;
            continue;
        }

        std::string_view body = text.substr(i + 1, semi - i - 1);
        char32_t codepoint = 0;
        bool recognized = false;

        if (!body.empty() && body[0] == '#') {
            std::size_t cursor = 1;
            unsigned base = 10;
            if (body.size() > 1 && (body[1] == 'x' || body[1] == 'X')) {
                base = 16;
                cursor = 2;
            }
            unsigned long value = 0;
            bool digits = body.size() > cursor;
            for (; cursor < body.size(); ++cursor) {
                char c = body[cursor];
                if (!isHexDigit(c) && !(base == 10 && c >= '0' && c <= '9')) {
                    digits = false;
                    break;
                }
                value = value * base + hexValue(c);
                if (value > 0x10FFFFUL) {
                    digits = false;
                    break;
                }
            }
            if (digits) {
                codepoint = static_cast<char32_t>(value);
                recognized = validXmlCodepoint(codepoint);
            }
        } else {
            auto found = entities.find(std::string(body));
            if (found != entities.end()) {
                codepoint = found->second;
                recognized = true;
            }
        }

        if (!recognized) {
            ok = false;
            local_error = "unknown or invalid XML entity: &" +
                          std::string(body) + ";";
            out.append(text.substr(i, semi - i + 1));
        } else {
            out += encodeUtf8(codepoint);
        }
        i = semi + 1;
    }

    if (valid != nullptr) *valid = ok;
    if (error != nullptr) *error = local_error;
    return out;
}

bool containsIllegalXmlCharacter(std::string_view utf8_text,
                                 std::size_t* byte_offset,
                                 char32_t* codepoint) {
    for (std::size_t i = 0; i < utf8_text.size();) {
        unsigned char first = static_cast<unsigned char>(utf8_text[i]);
        char32_t cp = 0;
        std::size_t length = 1;

        if (first < 0x80) {
            cp = first;
        } else if ((first & 0xE0) == 0xC0) {
            length = 2;
            if (i + 1 >= utf8_text.size() ||
                (static_cast<unsigned char>(utf8_text[i + 1]) & 0xC0) != 0x80) {
                if (byte_offset) *byte_offset = i;
                if (codepoint) *codepoint = first;
                return true;
            }
            cp = ((first & 0x1F) << 6) |
                 (static_cast<unsigned char>(utf8_text[i + 1]) & 0x3F);
        } else if ((first & 0xF0) == 0xE0) {
            length = 3;
            if (i + 2 >= utf8_text.size() ||
                (static_cast<unsigned char>(utf8_text[i + 1]) & 0xC0) != 0x80 ||
                (static_cast<unsigned char>(utf8_text[i + 2]) & 0xC0) != 0x80) {
                if (byte_offset) *byte_offset = i;
                if (codepoint) *codepoint = first;
                return true;
            }
            cp = ((first & 0x0F) << 12) |
                 ((static_cast<unsigned char>(utf8_text[i + 1]) & 0x3F) << 6) |
                 (static_cast<unsigned char>(utf8_text[i + 2]) & 0x3F);
        } else if ((first & 0xF8) == 0xF0) {
            length = 4;
            if (i + 3 >= utf8_text.size() ||
                (static_cast<unsigned char>(utf8_text[i + 1]) & 0xC0) != 0x80 ||
                (static_cast<unsigned char>(utf8_text[i + 2]) & 0xC0) != 0x80 ||
                (static_cast<unsigned char>(utf8_text[i + 3]) & 0xC0) != 0x80) {
                if (byte_offset) *byte_offset = i;
                if (codepoint) *codepoint = first;
                return true;
            }
            cp = ((first & 0x07) << 18) |
                 ((static_cast<unsigned char>(utf8_text[i + 1]) & 0x3F) << 12) |
                 ((static_cast<unsigned char>(utf8_text[i + 2]) & 0x3F) << 6) |
                 (static_cast<unsigned char>(utf8_text[i + 3]) & 0x3F);
        } else {
            if (byte_offset) *byte_offset = i;
            if (codepoint) *codepoint = first;
            return true;
        }

        if (!validXmlCodepoint(cp)) {
            if (byte_offset) *byte_offset = i;
            if (codepoint) *codepoint = cp;
            return true;
        }
        i += length;
    }
    return false;
}

std::size_t firstUtf8ByteDifference(std::string_view expected,
                                   std::string_view actual) {
    std::size_t common = std::min(expected.size(), actual.size());
    for (std::size_t i = 0; i < common; ++i) {
        if (expected[i] != actual[i]) return i;
    }
    return common;
}

std::string hexEncode(std::string_view bytes) {
    static const char digits[] = "0123456789abcdef";
    std::string out;
    out.reserve(bytes.size() * 2);
    for (unsigned char c : bytes) {
        out.push_back(digits[c >> 4]);
        out.push_back(digits[c & 0x0F]);
    }
    return out;
}

std::string jsonQuote(std::string_view text) {
    std::string out;
    out.push_back('"');
    for (unsigned char c : text) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buffer[7];
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", c);
                    out += buffer;
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    out.push_back('"');
    return out;
}

std::string utf8FragmentId(std::uint64_t byte_offset) {
    return "PF-utf8-" + std::to_string(byte_offset);
}

} // namespace brm
