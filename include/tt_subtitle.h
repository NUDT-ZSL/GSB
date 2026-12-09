#ifndef TT_SUBTITLE_H
#define TT_SUBTITLE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define TT_VERSION "1.0.0"

typedef struct TtResult TtResult;

typedef enum {
    TT_MODE_FAST = 0,
    TT_MODE_NAIVE = 1
} TtMode;

/* Parse one JSONL batch file and build the deterministic attribution result. */
TtResult *tt_process_path(const char *path, TtMode mode, char **error_message);

/* Performance-only naive baseline: repeated event-by-event regrouping and sorting. */
int tt_naive_benchmark_path(const char *path, uint64_t *checksum,
                             size_t *event_count, char **error_message);

void tt_result_free(TtResult *result);

/* Returns a malloc'd UTF-8 JSON document; caller frees with free(). */
char *tt_result_to_json(const TtResult *result);

int tt_result_write_json(const TtResult *result, const char *path, char **error_message);

/* Append deterministic fragment/event records to an append-only JSONL ledger. */
int tt_result_append_ledger(const TtResult *result, const char *path, char **error_message);

const char *tt_result_batch_id(const TtResult *result);
size_t tt_result_input_events(const TtResult *result);
size_t tt_result_fragment_count(const TtResult *result);
size_t tt_result_group_count(const TtResult *result);

/* Stream-filter an append-only ledger. Returns malloc'd JSONL text. */
int tt_ledger_read(const char *path,
                   const char *record_type,
                   const char *batch_id,
                   const char *fragment_id,
                   const char *event_id,
                   char **output,
                   char **error_message);

const char *tt_version(void);

#ifdef __cplusplus
}
#endif

#endif
