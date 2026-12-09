#include "json.h"

#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void append_utf8(char *output, size_t *length, uint32_t codepoint) {
    if (codepoint <= 0x7F) {
        output[(*length)++] = (char)codepoint;
    } else if (codepoint <= 0x7FF) {
        output[(*length)++] = (char)(0xC0 | (codepoint >> 6));
        output[(*length)++] = (char)(0x80 | (codepoint & 0x3F));
    } else if (codepoint <= 0xFFFF) {
        output[(*length)++] = (char)(0xE0 | (codepoint >> 12));
        output[(*length)++] = (char)(0x80 | ((codepoint >> 6) & 0x3F));
        output[(*length)++] = (char)(0x80 | (codepoint & 0x3F));
    } else {
        output[(*length)++] = (char)(0xF0 | (codepoint >> 18));
        output[(*length)++] = (char)(0x80 | ((codepoint >> 12) & 0x3F));
        output[(*length)++] = (char)(0x80 | ((codepoint >> 6) & 0x3F));
        output[(*length)++] = (char)(0x80 | (codepoint & 0x3F));
    }
}

static int hex_value(char character) {
    if (character >= '0' && character <= '9') return character - '0';
    if (character >= 'a' && character <= 'f') return character - 'a' + 10;
    if (character >= 'A' && character <= 'F') return character - 'A' + 10;
    return -1;
}

static int parse_hex4(const char *input, size_t length, size_t *position, uint32_t *value) {
    if (*position + 4 > length) return -1;
    uint32_t result = 0;
    for (int index = 0; index < 4; ++index) {
        int digit = hex_value(input[*position + index]);
        if (digit < 0) return -1;
        result = (result << 4) | (uint32_t)digit;
    }
    *position += 4;
    *value = result;
    return 0;
}

char *tt_json_decode_string(const char *input, size_t length) {
    char *output = malloc(length + 1);
    if (!output) return NULL;
    size_t output_length = 0;
    size_t position = 0;

    while (position < length) {
        unsigned char current = (unsigned char)input[position];
        if (current != '\\') {
            output[output_length++] = (char)current;
            ++position;
            continue;
        }

        ++position;
        if (position >= length) break;
        char escape = input[position++];
        switch (escape) {
            case '"': output[output_length++] = '"'; break;
            case '\\': output[output_length++] = '\\'; break;
            case '/': output[output_length++] = '/'; break;
            case 'b': output[output_length++] = '\b'; break;
            case 'f': output[output_length++] = '\f'; break;
            case 'n': output[output_length++] = '\n'; break;
            case 'r': output[output_length++] = '\r'; break;
            case 't': output[output_length++] = '\t'; break;
            case 'u': {
                uint32_t codepoint = 0;
                if (parse_hex4(input, length, &position, &codepoint) != 0) {
                    free(output);
                    return NULL;
                }
                if (codepoint >= 0xD800 && codepoint <= 0xDBFF &&
                    position + 6 <= length && input[position] == '\\' &&
                    input[position + 1] == 'u') {
                    position += 2;
                    uint32_t low = 0;
                    if (parse_hex4(input, length, &position, &low) != 0 ||
                        low < 0xDC00 || low > 0xDFFF) {
                        free(output);
                        return NULL;
                    }
                    codepoint = 0x10000 + ((codepoint - 0xD800) << 10) + (low - 0xDC00);
                }
                append_utf8(output, &output_length, codepoint);
                break;
            }
            default:
                free(output);
                return NULL;
        }
    }

    output[output_length] = '\0';
    return output;
}

static size_t find_key_value_start(const char *json, size_t length, const char *key) {
    size_t key_length = strlen(key);
    for (size_t index = 0; index + key_length + 2 <= length; ++index) {
        if (json[index] != '"') continue;
        if (memcmp(json + index + 1, key, key_length) != 0) continue;
        if (json[index + key_length + 1] != '"') continue;

        size_t position = index + key_length + 2;
        while (position < length && isspace((unsigned char)json[position])) ++position;
        if (position >= length || json[position] != ':') continue;
        ++position;
        while (position < length && isspace((unsigned char)json[position])) ++position;
        return position;
    }
    return 0;
}

int tt_json_extract_string(const char *json, size_t length,
                           const char *key, char **value) {
    *value = NULL;
    size_t start = find_key_value_start(json, length, key);
    if (!start || start >= length || json[start] != '"') return 0;

    size_t body_start = start + 1;
    size_t position = body_start;
    while (position < length) {
        if (json[position] == '\\') {
            position += 2;
            continue;
        }
        if (json[position] == '"') break;
        ++position;
    }
    if (position >= length) return 0;

    char *decoded = tt_json_decode_string(json + body_start, position - body_start);
    if (!decoded) return -1;
    *value = decoded;
    return 1;
}

int tt_json_extract_bool(const char *json, size_t length,
                         const char *key, int *value, int *present) {
    *present = 0;
    size_t start = find_key_value_start(json, length, key);
    if (!start || start >= length) return 0;
    if (length - start >= 4 && memcmp(json + start, "true", 4) == 0) {
        *value = 1;
        *present = 1;
        return 1;
    }
    if (length - start >= 5 && memcmp(json + start, "false", 5) == 0) {
        *value = 0;
        *present = 1;
        return 1;
    }
    return 0;
}

int tt_json_extract_i64(const char *json, size_t length,
                         const char *key, int64_t *value, int *present) {
    *present = 0;
    *value = 0;
    size_t start = find_key_value_start(json, length, key);
    if (!start || start >= length) return 0;

    size_t position = start;
    int negative = 0;
    if (json[position] == '-' || json[position] == '+') {
        negative = json[position] == '-';
        ++position;
    }
    if (position >= length || json[position] < '0' || json[position] > '9') return 0;

    int64_t magnitude = 0;
    while (position < length && json[position] >= '0' && json[position] <= '9') {
        magnitude = magnitude * 10 + (json[position] - '0');
        ++position;
    }
    *value = negative ? -magnitude : magnitude;
    *present = 1;
    return 1;
}

char *tt_json_escape_body(const char *value) {
    if (!value) value = "";
    size_t input_length = strlen(value);
    char *output = malloc(input_length * 6 + 1);
    if (!output) return NULL;
    size_t output_length = 0;

    for (size_t index = 0; index < input_length; ++index) {
        unsigned char current = (unsigned char)value[index];
        switch (current) {
            case '"':
                output[output_length++] = '\\'; output[output_length++] = '"'; break;
            case '\\':
                output[output_length++] = '\\'; output[output_length++] = '\\'; break;
            case '\b':
                output[output_length++] = '\\'; output[output_length++] = 'b'; break;
            case '\f':
                output[output_length++] = '\\'; output[output_length++] = 'f'; break;
            case '\n':
                output[output_length++] = '\\'; output[output_length++] = 'n'; break;
            case '\r':
                output[output_length++] = '\\'; output[output_length++] = 'r'; break;
            case '\t':
                output[output_length++] = '\\'; output[output_length++] = 't'; break;
            default:
                if (current < 0x20) {
                    output_length += (size_t)snprintf(output + output_length, 7,
                                                      "\\u%04x", current);
                } else {
                    output[output_length++] = (char)current;
                }
                break;
        }
    }
    output[output_length] = '\0';
    return output;
}

char *tt_json_quote(const char *value) {
    char *body = tt_json_escape_body(value);
    if (!body) return NULL;
    size_t body_length = strlen(body);
    char *quoted = malloc(body_length + 3);
    if (!quoted) {
        free(body);
        return NULL;
    }
    quoted[0] = '"';
    memcpy(quoted + 1, body, body_length);
    quoted[body_length + 1] = '"';
    quoted[body_length + 2] = '\0';
    free(body);
    return quoted;
}
