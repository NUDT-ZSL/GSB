#ifndef TT_INTERNAL_H
#define TT_INTERNAL_H

#include "tt_subtitle.h"
#include <stdio.h>

typedef enum {
    TT_OP_UPSERT = 0,
    TT_OP_REVISION = 1,
    TT_OP_CANCEL = 2
} TtOp;

typedef enum {
    TT_BOUNDARY_NONE = 0,
    TT_BOUNDARY_HEAD = 1,
    TT_BOUNDARY_MIDDLE = 2,
    TT_BOUNDARY_TAIL = 3,
    TT_BOUNDARY_WHOLE = 4
} TtBoundaryRole;

typedef struct {
    char *batch_id;
    int64_t batch_seq;
    size_t pos;
    int64_t stream_seq;
    char *event_id;
    TtOp op;

    char *fragment_id;
    char *turn_id;
    char *channel;
    char *language;
    int64_t seq;
    int64_t start_ms;
    int64_t end_ms;
    char *text;

    TtBoundaryRole boundary_role;
    int64_t piece_index;
    int64_t piece_count;

    char *target_event_id;
    char *target_fragment_id;
    char *revision_id;
    int64_t revision_seq;
    char *revision_text;
    int has_revision_text;
    int64_t revision_start_ms;
    int has_revision_start;
    int64_t revision_end_ms;
    int has_revision_end;

    char *cancel_id;
    char *reason;
} TtEvent;

typedef struct {
    TtEvent *events;
    size_t count;
    size_t capacity;
} TtEventArray;

typedef struct {
    const char *key;
    size_t value;
} TtHashEntry;

typedef struct {
    TtHashEntry *entries;
    size_t capacity;
    size_t count;
} TtStringMap;

void tt_event_array_init(TtEventArray *array);
void tt_event_array_free(TtEventArray *array);
int tt_parse_jsonl_file(const char *path, TtEventArray *events, char **error);

int tt_string_map_init(TtStringMap *map, size_t expected);
void tt_string_map_free(TtStringMap *map);
int tt_string_map_put(TtStringMap *map, const char *key, size_t value);
int tt_string_map_get(const TtStringMap *map, const char *key, size_t *value);

char *tt_normalize_language(const char *language);
char *tt_trim_copy(const char *value);

/* Build result from already parsed events. Takes ownership-free borrowed data. */
TtResult *tt_build_result(TtEventArray *events, TtMode mode, char **error);

/* Serialization helpers used by CLI and benchmark. */
char *tt_result_to_json_internal(const TtResult *result);

#endif
