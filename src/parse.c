#include "tt_internal.h"
#include "json.h"

#include <ctype.h>
#include <errno.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

void tt_event_array_init(TtEventArray *array) {
    array->events = NULL;
    array->count = 0;
    array->capacity = 0;
}

void tt_event_free(TtEvent *event) {
    if (!event) return;
    free(event->batch_id);
    free(event->event_id);
    free(event->fragment_id);
    free(event->turn_id);
    free(event->channel);
    free(event->language);
    free(event->text);
    free(event->target_event_id);
    free(event->target_fragment_id);
    free(event->revision_id);
    free(event->revision_text);
    free(event->cancel_id);
    free(event->reason);
    memset(event, 0, sizeof(*event));
}

void tt_event_array_free(TtEventArray *array) {
    if (!array) return;
    for (size_t index = 0; index < array->count; ++index) {
        tt_event_free(&array->events[index]);
    }
    free(array->events);
    array->events = NULL;
    array->count = 0;
    array->capacity = 0;
}

char *tt_trim_copy(const char *value) {
    if (!value) return strdup("");
    const char *begin = value;
    while (*begin && isspace((unsigned char)*begin)) ++begin;
    const char *end = value + strlen(value);
    while (end > begin && isspace((unsigned char)(end[-1]))) --end;
    size_t length = (size_t)(end - begin);
    char *result = malloc(length + 1);
    if (!result) return NULL;
    memcpy(result, begin, length);
    result[length] = '\0';
    return result;
}

char *tt_normalize_language(const char *language) {
    char *normalized = tt_trim_copy(language ? language : "");
    if (!normalized) return NULL;
    for (char *cursor = normalized; *cursor; ++cursor) {
        if (*cursor >= 'A' && *cursor <= 'Z') *cursor = (char)(*cursor + 32);
    }
    char *separator = strpbrk(normalized, "-_");
    if (separator) *separator = '\0';
    return normalized;
}

int tt_string_map_init(TtStringMap *map, size_t expected) {
    map->count = 0;
    map->capacity = 16;
    while (map->capacity < expected * 2 + 16) map->capacity *= 2;
    map->entries = calloc(map->capacity, sizeof(TtHashEntry));
    if (!map->entries) return -1;
    return 0;
}

void tt_string_map_free(TtStringMap *map) {
    free(map->entries);
    map->entries = NULL;
    map->capacity = 0;
    map->count = 0;
}

static uint64_t hash_string(const char *key) {
    uint64_t hash = 1469598103934665603ULL;
    for (const unsigned char *cursor = (const unsigned char *)key; *cursor; ++cursor) {
        hash ^= *cursor;
        hash *= 1099511628211ULL;
    }
    return hash;
}

int tt_string_map_put(TtStringMap *map, const char *key, size_t value) {
    if (!map->entries || !key) return -1;
    size_t mask = map->capacity - 1;
    size_t index = (size_t)(hash_string(key) & mask);
    while (map->entries[index].key) {
        if (strcmp(map->entries[index].key, key) == 0) {
            map->entries[index].value = value;
            return 0;
        }
        index = (index + 1) & mask;
    }
    map->entries[index].key = key;
    map->entries[index].value = value;
    ++map->count;
    return 0;
}

int tt_string_map_get(const TtStringMap *map, const char *key, size_t *value) {
    if (!map->entries || !key) return 0;
    size_t mask = map->capacity - 1;
    size_t index = (size_t)(hash_string(key) & mask);
    while (map->entries[index].key) {
        if (strcmp(map->entries[index].key, key) == 0) {
            *value = map->entries[index].value;
            return 1;
        }
        index = (index + 1) & mask;
    }
    return 0;
}

static void set_error(char **error, const char *format, ...) {
    if (!error) return;
    va_list arguments;
    va_start(arguments, format);
    va_list copy;
    va_copy(copy, arguments);
    int needed = vsnprintf(NULL, 0, format, copy);
    va_end(copy);
    if (needed < 0) {
        va_end(arguments);
        return;
    }
    char *message = malloc((size_t)needed + 1);
    if (message) {
        vsnprintf(message, (size_t)needed + 1, format, arguments);
        *error = message;
    }
    va_end(arguments);
}

static int read_optional_string(const char *line, size_t length,
                               const char *key, char **destination) {
    int result = tt_json_extract_string(line, length, key, destination);
    if (result < 0) return -1;
    return 0;
}

static TtOp parse_op(const char *value, char **error, size_t line_number) {
    if (!value || !*value || strcmp(value, "upsert") == 0) return TT_OP_UPSERT;
    if (strcmp(value, "revision") == 0) return TT_OP_REVISION;
    if (strcmp(value, "cancel") == 0) return TT_OP_CANCEL;
    set_error(error, "line %zu: unknown op '%s'", line_number, value);
    return -1;
}

static TtBoundaryRole parse_boundary(const char *value, char **error, size_t line_number) {
    if (!value || !*value || strcmp(value, "none") == 0) return TT_BOUNDARY_NONE;
    if (strcmp(value, "head") == 0) return TT_BOUNDARY_HEAD;
    if (strcmp(value, "middle") == 0) return TT_BOUNDARY_MIDDLE;
    if (strcmp(value, "tail") == 0) return TT_BOUNDARY_TAIL;
    if (strcmp(value, "whole") == 0) return TT_BOUNDARY_WHOLE;
    set_error(error, "line %zu: unknown boundary_role '%s'", line_number, value);
    return -1;
}

int tt_parse_jsonl_file(const char *path, TtEventArray *events, char **error) {
    FILE *file = fopen(path, "r");
    if (!file) {
        set_error(error, "cannot open batch file '%s': %s", path, strerror(errno));
        return -1;
    }

    char *line = NULL;
    size_t line_capacity = 0;
    ssize_t read_length;
    size_t record_index = 0;
    int status = -1;

    while ((read_length = getline(&line, &line_capacity, file)) >= 0) {
        size_t length = (size_t)read_length;
        while (length > 0 && (line[length - 1] == '\n' || line[length - 1] == '\r')) {
            line[--length] = '\0';
        }
        if (length == 0) continue;

        TtEvent event;
        memset(&event, 0, sizeof(event));
        event.pos = record_index;
        event.stream_seq = (int64_t)record_index;
        event.batch_seq = 0;
        event.op = TT_OP_UPSERT;
        event.boundary_role = TT_BOUNDARY_NONE;

        char *op_text = NULL;
        char *boundary_text = NULL;
        int64_t number = 0;
        int present = 0;

        if (read_optional_string(line, length, "batch_id", &event.batch_id) != 0 ||
            read_optional_string(line, length, "event_id", &event.event_id) != 0 ||
            read_optional_string(line, length, "op", &op_text) != 0 ||
            read_optional_string(line, length, "fragment_id", &event.fragment_id) != 0 ||
            read_optional_string(line, length, "turn_id", &event.turn_id) != 0 ||
            read_optional_string(line, length, "channel", &event.channel) != 0 ||
            read_optional_string(line, length, "language", &event.language) != 0 ||
            read_optional_string(line, length, "text", &event.text) != 0 ||
            read_optional_string(line, length, "boundary_role", &boundary_text) != 0 ||
            read_optional_string(line, length, "target_event_id", &event.target_event_id) != 0 ||
            read_optional_string(line, length, "target_fragment_id", &event.target_fragment_id) != 0 ||
            read_optional_string(line, length, "revision_id", &event.revision_id) != 0 ||
            read_optional_string(line, length, "revision_text", &event.revision_text) != 0 ||
            read_optional_string(line, length, "cancel_id", &event.cancel_id) != 0 ||
            read_optional_string(line, length, "reason", &event.reason) != 0) {
            set_error(error, "line %zu: invalid JSON string", record_index + 1);
            tt_event_free(&event);
            free(op_text);
            free(boundary_text);
            goto cleanup;
        }

        if (tt_json_extract_i64(line, length, "pos", &number, &present) == 1 && present)
            event.pos = (size_t)number;
        if (tt_json_extract_i64(line, length, "stream_seq", &number, &present) == 1 && present)
            event.stream_seq = number;
        if (tt_json_extract_i64(line, length, "batch_seq", &number, &present) == 1 && present)
            event.batch_seq = number;
        if (tt_json_extract_i64(line, length, "seq", &number, &present) == 1 && present)
            event.seq = number;
        if (tt_json_extract_i64(line, length, "start_ms", &number, &present) == 1 && present)
            event.start_ms = number;
        if (tt_json_extract_i64(line, length, "end_ms", &number, &present) == 1 && present)
            event.end_ms = number;
        if (tt_json_extract_i64(line, length, "piece_index", &number, &present) == 1 && present)
            event.piece_index = number;
        if (tt_json_extract_i64(line, length, "piece_count", &number, &present) == 1 && present)
            event.piece_count = number;
        if (tt_json_extract_i64(line, length, "revision_seq", &number, &present) == 1 && present)
            event.revision_seq = number;
        if (tt_json_extract_i64(line, length, "revision_start_ms", &number, &present) == 1 && present) {
            event.revision_start_ms = number;
            event.has_revision_start = 1;
        }
        if (tt_json_extract_i64(line, length, "revision_end_ms", &number, &present) == 1 && present) {
            event.revision_end_ms = number;
            event.has_revision_end = 1;
        }
        event.has_revision_text = (event.revision_text != NULL);

        event.op = parse_op(op_text, error, record_index + 1);
        if ((int)event.op < 0) {
            tt_event_free(&event);
            free(op_text);
            free(boundary_text);
            goto cleanup;
        }
        event.boundary_role = parse_boundary(boundary_text, error, record_index + 1);
        if ((int)event.boundary_role < 0) {
            tt_event_free(&event);
            free(op_text);
            free(boundary_text);
            goto cleanup;
        }

        if (!event.event_id || !*event.event_id) {
            set_error(error, "line %zu: missing event_id", record_index + 1);
            tt_event_free(&event);
            free(op_text);
            free(boundary_text);
            goto cleanup;
        }
        if (!event.batch_id || !*event.batch_id) {
            const char *slash = strrchr(path, '/');
            event.batch_id = strdup(slash ? slash + 1 : path);
        }

        if (events->count == events->capacity) {
            size_t new_capacity = events->capacity ? events->capacity * 2 : 64;
            TtEvent *new_events = realloc(events->events, new_capacity * sizeof(*new_events));
            if (!new_events) {
                set_error(error, "out of memory while parsing %s", path);
                tt_event_free(&event);
                free(op_text);
                free(boundary_text);
                goto cleanup;
            }
            events->events = new_events;
            events->capacity = new_capacity;
        }
        events->events[events->count++] = event;
        ++record_index;
        free(op_text);
        free(boundary_text);
    }

    if (ferror(file)) {
        set_error(error, "error reading batch file '%s': %s", path, strerror(errno));
        goto cleanup;
    }
    status = 0;

cleanup:
    free(line);
    fclose(file);
    if (status != 0) tt_event_array_free(events);
    return status;
}
