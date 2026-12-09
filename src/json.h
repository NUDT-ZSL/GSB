#ifndef TT_JSON_H
#define TT_JSON_H

#include <stddef.h>
#include <stdint.h>

/* Decode a JSON string token body (without surrounding quotes). */
char *tt_json_decode_string(const char *input, size_t length);

/* Find "key" followed by ':' and decode its string value. */
int tt_json_extract_string(const char *json, size_t length,
                           const char *key, char **value);

int tt_json_extract_bool(const char *json, size_t length,
                         const char *key, int *value, int *present);

int tt_json_extract_i64(const char *json, size_t length,
                        const char *key, int64_t *value, int *present);

/* Encode a NUL-terminated UTF-8 string as a JSON string body (no quotes). */
char *tt_json_escape_body(const char *value);

/* Encode a complete quoted JSON string. */
char *tt_json_quote(const char *value);

#endif
