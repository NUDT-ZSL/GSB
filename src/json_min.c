#include "json_min.h"

#include <ctype.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const char *p;
    const char *start;
    const char *end;
    char error[256];
} j_parser;

static void j_fail(j_parser *parser, const char *message) {
    if (parser->error[0] == '\0') {
        snprintf(parser->error, sizeof(parser->error), "%s near offset %td",
                 message, parser->p - parser->start);
    }
}

static void skip_ws(j_parser *parser) {
    while (parser->p < parser->end &&
           (*parser->p == ' ' || *parser->p == '\t' || *parser->p == '\n' || *parser->p == '\r')) {
        parser->p++;
    }
}

static j_value *j_new(j_type type) {
    j_value *value = (j_value *)calloc(1, sizeof(*value));
    if (value) value->type = type;
    return value;
}

static char *decode_string(j_parser *parser) {
    if (parser->p >= parser->end || *parser->p != '"') {
        j_fail(parser, "expected string");
        return NULL;
    }
    parser->p++;
    size_t capacity = 64;
    size_t length = 0;
    char *out = (char *)malloc(capacity);
    if (!out) return NULL;

    while (parser->p < parser->end) {
        char ch = *parser->p++;
        if (ch == '"') {
            out[length] = '\0';
            return out;
        }
        if (ch == '\\') {
            if (parser->p >= parser->end) break;
            char esc = *parser->p++;
            char decoded = 0;
            switch (esc) {
                case '"': decoded = '"'; break;
                case '\\': decoded = '\\'; break;
                case '/': decoded = '/'; break;
                case 'b': decoded = '\b'; break;
                case 'f': decoded = '\f'; break;
                case 'n': decoded = '\n'; break;
                case 'r': decoded = '\r'; break;
                case 't': decoded = '\t'; break;
                case 'u': {
                    /* 配置中的字符串均为 ASCII；对 \uXXXX 做基础处理，UTF-8 代理对按替换字符处理。 */
                    if (parser->p + 4 > parser->end) { j_fail(parser, "bad unicode escape"); free(out); return NULL; }
                    unsigned code = 0;
                    for (int i = 0; i < 4; i++) {
                        char hex = *parser->p++;
                        code <<= 4;
                        if (hex >= '0' && hex <= '9') code |= (unsigned)(hex - '0');
                        else if (hex >= 'a' && hex <= 'f') code |= (unsigned)(hex - 'a' + 10);
                        else if (hex >= 'A' && hex <= 'F') code |= (unsigned)(hex - 'A' + 10);
                        else { j_fail(parser, "bad unicode hex"); free(out); return NULL; }
                    }
                    if (code < 0x80) decoded = (char)code;
                    else if (code < 0x800) {
                        if (length + 3 >= capacity) { capacity *= 2; out = (char *)realloc(out, capacity); }
                        out[length++] = (char)(0xC0 | (code >> 6));
                        out[length++] = (char)(0x80 | (code & 0x3F));
                        continue;
                    } else {
                        if (length + 4 >= capacity) { capacity *= 2; out = (char *)realloc(out, capacity); }
                        out[length++] = (char)(0xE0 | (code >> 12));
                        out[length++] = (char)(0x80 | ((code >> 6) & 0x3F));
                        out[length++] = (char)(0x80 | (code & 0x3F));
                        continue;
                    }
                    break;
                }
                default:
                    j_fail(parser, "bad escape");
                    free(out);
                    return NULL;
            }
            ch = decoded;
        }
        if (length + 2 >= capacity) {
            capacity *= 2;
            char *grown = (char *)realloc(out, capacity);
            if (!grown) { free(out); return NULL; }
            out = grown;
        }
        out[length++] = ch;
    }
    j_fail(parser, "unterminated string");
    free(out);
    return NULL;
}

static j_value *parse_value(j_parser *parser);

static j_value *parse_number(j_parser *parser) {
    const char *start = parser->p;
    int is_integer = 1;
    if (parser->p < parser->end && *parser->p == '-') parser->p++;
    while (parser->p < parser->end) {
        char ch = *parser->p;
        if (isdigit((unsigned char)ch)) { parser->p++; continue; }
        if (ch == '.' || ch == 'e' || ch == 'E' || ch == '+' || ch == '-') {
            is_integer = 0;
            parser->p++;
            continue;
        }
        break;
    }
    size_t len = (size_t)(parser->p - start);
    char *token = (char *)malloc(len + 1);
    if (!token) return NULL;
    memcpy(token, start, len);
    token[len] = '\0';
    j_value *value = j_new(J_NUM);
    if (!value) { free(token); return NULL; }
    errno = 0;
    value->number = strtod(token, NULL);
    if (is_integer) {
        value->is_integer = 1;
        value->integer = (int64_t)strtoll(token, NULL, 10);
    }
    free(token);
    return value;
}

static j_value *parse_array(j_parser *parser) {
    j_value *array = j_new(J_ARR);
    if (!array) return NULL;
    parser->p++; /* [ */
    skip_ws(parser);
    if (parser->p < parser->end && *parser->p == ']') { parser->p++; return array; }
    for (;;) {
        skip_ws(parser);
        j_value *item = parse_value(parser);
        if (!item) { j_free(array); return NULL; }
        j_value **grown = (j_value **)realloc(array->items, (array->item_count + 1) * sizeof(*grown));
        if (!grown) { j_free(item); j_free(array); return NULL; }
        array->items = grown;
        array->items[array->item_count++] = item;
        skip_ws(parser);
        if (parser->p >= parser->end) { j_fail(parser, "unterminated array"); j_free(array); return NULL; }
        if (*parser->p == ',') { parser->p++; continue; }
        if (*parser->p == ']') { parser->p++; return array; }
        j_fail(parser, "expected ',' or ']'");
        j_free(array);
        return NULL;
    }
}

static j_value *parse_object(j_parser *parser) {
    j_value *object = j_new(J_OBJ);
    if (!object) return NULL;
    parser->p++; /* { */
    skip_ws(parser);
    if (parser->p < parser->end && *parser->p == '}') { parser->p++; return object; }
    for (;;) {
        skip_ws(parser);
        char *key = decode_string(parser);
        if (!key) { j_free(object); return NULL; }
        skip_ws(parser);
        if (parser->p >= parser->end || *parser->p != ':') {
            j_fail(parser, "expected ':'"); free(key); j_free(object); return NULL;
        }
        parser->p++;
        skip_ws(parser);
        j_value *value = parse_value(parser);
        if (!value) { free(key); j_free(object); return NULL; }
        j_prop *grown = (j_prop *)realloc(object->props, (object->prop_count + 1) * sizeof(*object->props));
        if (!grown) { free(key); j_free(value); j_free(object); return NULL; }
        object->props = grown;
        object->props[object->prop_count].key = key;
        object->props[object->prop_count].value = value;
        object->prop_count++;
        skip_ws(parser);
        if (parser->p >= parser->end) { j_fail(parser, "unterminated object"); j_free(object); return NULL; }
        if (*parser->p == ',') { parser->p++; continue; }
        if (*parser->p == '}') { parser->p++; return object; }
        j_fail(parser, "expected ',' or '}'");
        j_free(object);
        return NULL;
    }
}

static j_value *parse_value(j_parser *parser) {
    skip_ws(parser);
    if (parser->p >= parser->end) { j_fail(parser, "unexpected end"); return NULL; }
    char ch = *parser->p;
    if (ch == '{') return parse_object(parser);
    if (ch == '[') return parse_array(parser);
    if (ch == '"') {
        char *text = decode_string(parser);
        if (!text) return NULL;
        j_value *value = j_new(J_STR);
        if (!value) { free(text); return NULL; }
        value->string = text;
        return value;
    }
    if (ch == '-' || (ch >= '0' && ch <= '9')) return parse_number(parser);
    if (strncmp(parser->p, "true", 4) == 0) { parser->p += 4; j_value *v = j_new(J_BOOL); if (v) v->boolean = 1; return v; }
    if (strncmp(parser->p, "false", 5) == 0) { parser->p += 5; return j_new(J_BOOL); }
    if (strncmp(parser->p, "null", 4) == 0) { parser->p += 4; return j_new(J_NULL); }
    j_fail(parser, "unexpected token");
    return NULL;
}

j_value *j_parse_buffer(const char *text, size_t length, char *err, size_t err_len) {
    j_parser parser;
    parser.p = text;
    parser.start = text;
    parser.end = text + length;
    parser.error[0] = '\0';
    j_value *root = parse_value(&parser);
    if (!root) {
        if (err && err_len) snprintf(err, err_len, "%s", parser.error);
        return NULL;
    }
    skip_ws(&parser);
    if (parser.p != parser.end) {
        if (err && err_len) snprintf(err, err_len, "trailing content at offset %td", parser.p - text);
        j_free(root);
        return NULL;
    }
    return root;
}

j_value *j_parse_file(const char *path, char *err, size_t err_len) {
    FILE *file = fopen(path, "rb");
    if (!file) {
        if (err && err_len) snprintf(err, err_len, "cannot open %s: %s", path, strerror(errno));
        return NULL;
    }
    if (fseek(file, 0, SEEK_END) != 0) { fclose(file); if (err) snprintf(err, err_len, "seek failed"); return NULL; }
    long size_long = ftell(file);
    if (size_long < 0) { fclose(file); if (err) snprintf(err, err_len, "ftell failed"); return NULL; }
    rewind(file);
    size_t size = (size_t)size_long;
    char *buffer = (char *)malloc(size + 1);
    if (!buffer) { fclose(file); if (err) snprintf(err, err_len, "out of memory"); return NULL; }
    size_t read_count = fread(buffer, 1, size, file);
    buffer[read_count] = '\0';
    fclose(file);
    j_value *root = j_parse_buffer(buffer, read_count, err, err_len);
    free(buffer);
    return root;
}

void j_free(j_value *value) {
    if (!value) return;
    if (value->type == J_STR) free(value->string);
    if (value->type == J_ARR) {
        for (size_t i = 0; i < value->item_count; i++) j_free(value->items[i]);
        free(value->items);
    }
    if (value->type == J_OBJ) {
        for (size_t i = 0; i < value->prop_count; i++) {
            free(value->props[i].key);
            j_free(value->props[i].value);
        }
        free(value->props);
    }
    free(value);
}

const j_value *j_obj_get(const j_value *object, const char *key) {
    if (!object || object->type != J_OBJ || !key) return NULL;
    for (size_t i = 0; i < object->prop_count; i++) {
        if (strcmp(object->props[i].key, key) == 0) return object->props[i].value;
    }
    return NULL;
}

const char *j_get_string(const j_value *object, const char *key, const char *fallback) {
    const j_value *value = j_obj_get(object, key);
    return (value && value->type == J_STR) ? value->string : fallback;
}

double j_get_number(const j_value *object, const char *key, double fallback) {
    const j_value *value = j_obj_get(object, key);
    return (value && value->type == J_NUM) ? value->number : fallback;
}

int64_t j_get_int(const j_value *object, const char *key, int64_t fallback) {
    const j_value *value = j_obj_get(object, key);
    if (!value || value->type != J_NUM) return fallback;
    return value->is_integer ? value->integer : (int64_t)value->number;
}

int j_get_bool(const j_value *object, const char *key, int fallback) {
    const j_value *value = j_obj_get(object, key);
    return (value && value->type == J_BOOL) ? value->boolean : fallback;
}
