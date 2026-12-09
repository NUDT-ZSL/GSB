/* 极简 JSON DOM 解析器（仅用于小型结构化配置；记录热路径使用行扫描器）。 */
#ifndef GLACIER_JSON_MIN_H
#define GLACIER_JSON_MIN_H

#include <stddef.h>
#include <stdint.h>

typedef enum {
    J_NULL = 0,
    J_BOOL,
    J_NUM,
    J_STR,
    J_ARR,
    J_OBJ
} j_type;

typedef struct j_value j_value;

typedef struct {
    char *key;
    j_value *value;
} j_prop;

struct j_value {
    j_type type;
    int boolean;
    double number;
    int64_t integer;
    int is_integer;
    char *string;
    j_value **items;
    size_t item_count;
    j_prop *props;
    size_t prop_count;
};

/* 解析整个文件/缓冲区；失败返回 NULL 并把错误写入 err（可为 NULL）。返回值用 j_free 释放。 */
j_value *j_parse_file(const char *path, char *err, size_t err_len);
j_value *j_parse_buffer(const char *text, size_t length, char *err, size_t err_len);
void j_free(j_value *value);

const j_value *j_obj_get(const j_value *object, const char *key);
const char *j_get_string(const j_value *object, const char *key, const char *fallback);
double j_get_number(const j_value *object, const char *key, double fallback);
int64_t j_get_int(const j_value *object, const char *key, int64_t fallback);
int j_get_bool(const j_value *object, const char *key, int fallback);

#endif
