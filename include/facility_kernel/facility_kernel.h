#ifndef FACILITY_KERNEL_FACILITY_KERNEL_H
#define FACILITY_KERNEL_FACILITY_KERNEL_H

#include <stddef.h>
#include <stdint.h>

#define FK_ABI_VERSION 1u

#if defined(_WIN32)
#  if defined(FACILITY_KERNEL_EXPORTS)
#    define FK_API __declspec(dllexport)
#  else
#    define FK_API __declspec(dllimport)
#  endif
#else
#  define FK_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef enum fk_status {
  FK_OK = 0,
  FK_INVALID_ARGUMENT = 1,
  FK_PARSE_ERROR = 2,
  FK_NOMEMORY = 3,
  FK_INTERNAL_ERROR = 4
} fk_status;

typedef struct fk_options {
  uint32_t abi_version;
  const char *status_filter;
  uint32_t reserved;
} fk_options;

typedef struct fk_result {
  uint32_t abi_version;
  uint32_t struct_size;
  uint64_t bytes_processed;
  uint64_t physical_records;
  uint64_t valid_records;
  uint64_t unique_facilities;
  uint64_t duplicate_records;
  uint64_t invalid_records;
  uint64_t conflicting_duplicates;
  uint64_t candidate_facilities;
  uint64_t district_count;
  uint64_t status_filter_matched;
  const char *json;
} fk_result;

typedef struct fk_session fk_session;

FK_API void fk_options_init(fk_options *options);

FK_API fk_status fk_session_create(const fk_options *options,
                                    fk_session **session_out);

/* Feeds one arbitrary byte range. The session copies only incomplete
   record bytes and compact per-facility state; input buffers may be
   reused immediately after this call returns. */
FK_API fk_status fk_session_feed(fk_session *session,
                                 const void *data,
                                 size_t length);

/* Finalizes ordering/aggregation and allocates result.json. The result
   must be released with fk_result_free. The session remains owned by
   the caller and must be destroyed with fk_session_destroy. */
FK_API fk_status fk_session_finish(fk_session *session,
                                   fk_result **result_out);

FK_API void fk_result_free(fk_result *result);
FK_API void fk_session_destroy(fk_session *session);

/* Stateless one-call entry point for external high-frequency callers.
   Every call owns a private parser/session and has no reusable global
   parser or result buffer. */
FK_API fk_status fk_process_snapshot(const void *data,
                                     size_t length,
                                     const fk_options *options,
                                     fk_result **result_out);

FK_API const char *fk_version(void);
FK_API const char *fk_status_string(fk_status status);

#ifdef __cplusplus
}
#endif

#endif
