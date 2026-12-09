#include "glacier_reduce.h"
#include "sha256.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    char *data;
    size_t length;
    size_t capacity;
} strbuf;

static void sb_init(strbuf *buffer) { memset(buffer, 0, sizeof(*buffer)); }

static int sb_reserve(strbuf *buffer, size_t extra) {
    if (buffer->length + extra + 1 <= buffer->capacity) return 0;
    size_t capacity = buffer->capacity ? buffer->capacity : 256;
    while (capacity < buffer->length + extra + 1) capacity *= 2;
    char *grown = (char *)realloc(buffer->data, capacity);
    if (!grown) return -1;
    buffer->data = grown;
    buffer->capacity = capacity;
    return 0;
}

static int sb_append(strbuf *buffer, const char *text) {
    size_t length = strlen(text);
    if (sb_reserve(buffer, length) != 0) return -1;
    memcpy(buffer->data + buffer->length, text, length + 1);
    buffer->length += length;
    return 0;
}

static int sb_appendf(strbuf *buffer, const char *format, ...) {
    va_list args;
    va_start(args, format);
    int needed = vsnprintf(NULL, 0, format, args);
    va_end(args);
    if (needed < 0 || sb_reserve(buffer, (size_t)needed) != 0) return -1;
    va_start(args, format);
    vsnprintf(buffer->data + buffer->length, (size_t)(needed + 1), format, args);
    va_end(args);
    buffer->length += (size_t)needed;
    return 0;
}

static void sb_free(strbuf *buffer) { free(buffer->data); memset(buffer, 0, sizeof(*buffer)); }

static void usage(void) {
    fputs(
        "Usage:\n"
        "  glacier process --records R.jsonl --windows W.json --rules R.json \\\n"
        "      --result OUT.json [--assignments OUT.jsonl] [--ledger LEDGER.jsonl] \\\n"
        "      [--ledger-max-entries N] [--batch-id ID] [--audit-seq N] [--kernel fast|naive]\n"
        "  glacier bench --records R.jsonl --windows W.json --rules R.json \\\n"
        "      [--mode fast|naive] [--warmup N] [--count N] [--timings OUT.jsonl] [--core]\n"
        "  glacier merge --input CHUNK1.json [--input CHUNK2.json ...] [--inputs a,b] \\\n"
        "      --rules R.json --result OUT.json [--batch-id ID]\n"
        "  glacier version\n",
        stdout);
}

static const char *option_value(int argc, char **argv, const char *name) {
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], name) == 0) {
            if (i + 1 >= argc) return NULL;
            return argv[i + 1];
        }
        size_t name_length = strlen(name);
        if (strncmp(argv[i], name, name_length) == 0 && argv[i][name_length] == '=') {
            return argv[i] + name_length + 1;
        }
    }
    return NULL;
}

static int option_present(int argc, char **argv, const char *name) {
    for (int i = 1; i < argc; i++) if (strcmp(argv[i], name) == 0) return 1;
    return 0;
}

static void utc_timestamp(char *output, size_t size) {
    time_t now = time(NULL);
    struct tm broken;
    gmtime_r(&now, &broken);
    strftime(output, size, "%Y-%m-%dT%H:%M:%SZ", &broken);
}

static int run_process(int argc, char **argv) {
    const char *records_path = option_value(argc, argv, "--records");
    const char *windows_path = option_value(argc, argv, "--windows");
    const char *rules_path = option_value(argc, argv, "--rules");
    const char *result_path = option_value(argc, argv, "--result");
    const char *assignments_path = option_value(argc, argv, "--assignments");
    const char *ledger_path = option_value(argc, argv, "--ledger");
    const char *batch_id = option_value(argc, argv, "--batch-id");
    const char *kernel_name = option_value(argc, argv, "--kernel");
    const char *ledger_max_text = option_value(argc, argv, "--ledger-max-entries");
    if (!ledger_max_text) ledger_max_text = option_value(argc, argv, "--ledger-max");
    const char *audit_seq_text = option_value(argc, argv, "--audit-seq");

    if (!records_path || !windows_path || !rules_path || !result_path) {
        fputs("error: --records, --windows, --rules and --result are required\n", stderr);
        usage();
        return 2;
    }
    int use_naive = kernel_name && strcmp(kernel_name, "naive") == 0;
    const char *kernel_label = use_naive ? "naive" : "fast";
    int ledger_max = ledger_max_text ? atoi(ledger_max_text) : 2048;
    if (ledger_max < 1) ledger_max = 2048;
    int audit_seq = audit_seq_text ? atoi(audit_seq_text) : 0;
    if (!batch_id) batch_id = "";

    gr_engine engine;
    gr_engine_init(&engine);
    gr_status status = gr_engine_load_windows(&engine, windows_path);
    if (status == GR_OK) status = gr_engine_load_rules(&engine, rules_path);
    if (status != GR_OK) {
        fprintf(stderr, "error: cannot load configuration: %s\n", gr_status_str(status));
        gr_engine_free(&engine);
        return 2;
    }

    gr_stats stats;
    gr_stats_init(&stats, engine.segment_count);

    FILE *assign_file = NULL;
    if (assignments_path) {
        assign_file = fopen(assignments_path, "wb");
        if (!assign_file) {
            fprintf(stderr, "error: cannot open assignments output %s\n", assignments_path);
            gr_stats_free(&stats); gr_engine_free(&engine);
            return 2;
        }
    }

    int64_t started = gr_now_ns();
    status = use_naive
        ? gr_engine_process_naive(&engine, records_path, &stats, assign_file)
        : gr_engine_process_fast(&engine, records_path, &stats, assign_file);
    int64_t elapsed_ns = gr_now_ns() - started;

    if (assign_file) fclose(assign_file);
    if (status != GR_OK) {
        fprintf(stderr, "error: processing failed: %s\n", gr_status_str(status));
        gr_stats_free(&stats); gr_engine_free(&engine);
        return 1;
    }

    status = gr_write_result_json(&engine, &stats, batch_id, kernel_label, result_path);
    if (status != GR_OK) {
        fprintf(stderr, "error: cannot write result %s\n", result_path);
        gr_stats_free(&stats); gr_engine_free(&engine);
        return 1;
    }

    char sha_hex[65];
    status = gr_sha256_file(result_path, sha_hex);
    if (status != GR_OK) sha_hex[0] = '\0';
    int peak_rss_kb = gr_read_vm_hwm_kb();

    if (ledger_path) {
        strbuf entry;
        sb_init(&entry);
        char timestamp[32];
        utc_timestamp(timestamp, sizeof(timestamp));
        sb_appendf(&entry,
                   "{\"schema\":\"%s\",\"seq\":%d,\"ts_utc\":\"%s\",\"batch_id\":",
                   GLACIER_AUDIT_SCHEMA, audit_seq, timestamp);
        /* batch_id 为受控配置值；仍做最小转义。 */
        sb_append(&entry, "\"");
        for (const char *p = batch_id; *p; p++) {
            if (*p == '"' || *p == '\\') sb_appendf(&entry, "\\%c", *p);
            else sb_appendf(&entry, "%c", *p);
        }
        sb_appendf(&entry, "\",\"kernel\":\"%s\",\"record_count\":%lld,\"unassigned_count\":%lld,",
                   kernel_label, (long long)stats.record_count, (long long)stats.unassigned_count);
        sb_append(&entry, "\"assigned_counts\":{");
        for (size_t i = 0; i < engine.segment_count; i++) {
            if (i) sb_append(&entry, ",");
            sb_appendf(&entry, "\"%s\":%d", engine.segments[i].id, stats.assigned_counts[i]);
        }
        sb_append(&entry, "},\"effective_counts\":{");
        for (size_t i = 0; i < engine.segment_count; i++) {
            if (i) sb_append(&entry, ",");
            sb_appendf(&entry, "\"%s\":%d", engine.segments[i].id, stats.effective_counts[i]);
        }
        sb_appendf(&entry, "},\"elapsed_ns\":%lld,\"peak_rss_kb\":%d,\"result_sha256\":\"%s\"}",
                   (long long)elapsed_ns, peak_rss_kb, sha_hex);
        gr_status ledger_status = gr_ledger_append(ledger_path, entry.data, ledger_max);
        sb_free(&entry);
        if (ledger_status != GR_OK) {
            fprintf(stderr, "error: cannot append ledger %s\n", ledger_path);
            gr_stats_free(&stats); gr_engine_free(&engine);
            return 1;
        }
    }

    printf("{\"ok\":true,\"kernel\":\"%s\",\"elapsed_ns\":%lld,\"peak_rss_kb\":%d,"
           "\"record_count\":%lld,\"unassigned_count\":%lld,\"result_sha256\":\"%s\"}\n",
           kernel_label, (long long)elapsed_ns, peak_rss_kb,
           (long long)stats.record_count, (long long)stats.unassigned_count, sha_hex);

    gr_stats_free(&stats);
    gr_engine_free(&engine);
    return 0;
}

static int compare_int64(const void *left, const void *right) {
    int64_t a = *(const int64_t *)left;
    int64_t b = *(const int64_t *)right;
    return (a > b) - (a < b);
}

static int run_bench(int argc, char **argv) {
    const char *records_path = option_value(argc, argv, "--records");
    const char *windows_path = option_value(argc, argv, "--windows");
    const char *rules_path = option_value(argc, argv, "--rules");
    const char *mode = option_value(argc, argv, "--mode");
    const char *warmup_text = option_value(argc, argv, "--warmup");
    const char *count_text = option_value(argc, argv, "--count");
    const char *timings_path = option_value(argc, argv, "--timings");
    int core_protocol = option_present(argc, argv, "--core");
    if (!records_path || !windows_path || !rules_path) {
        fputs("error: --records, --windows and --rules are required\n", stderr);
        return 2;
    }
    int use_naive = mode && strcmp(mode, "naive") == 0;
    int warmup = warmup_text ? atoi(warmup_text) : 8;
    int count = count_text ? atoi(count_text) : 64;
    if (warmup < 0) warmup = 0;
    if (count < 1) count = 1;

    gr_engine engine;
    gr_engine_init(&engine);
    gr_status status = gr_engine_load_windows(&engine, windows_path);
    if (status == GR_OK) status = gr_engine_load_rules(&engine, rules_path);
    if (status != GR_OK) {
        fprintf(stderr, "error: cannot load configuration: %s\n", gr_status_str(status));
        gr_engine_free(&engine);
        return 2;
    }
    gr_stats stats;
    gr_stats_init(&stats, engine.segment_count);

    gr_core_record *core_records = NULL;
    size_t core_count = 0;
    if (core_protocol) {
        status = gr_load_core_records(records_path, &core_records, &core_count);
        if (status != GR_OK) {
            fprintf(stderr, "error: cannot decode core records: %s\n", gr_status_str(status));
            gr_stats_free(&stats); gr_engine_free(&engine);
            return 1;
        }
    }

    FILE *timings = timings_path ? fopen(timings_path, "wb") : NULL;
    if (timings_path && !timings) {
        fprintf(stderr, "error: cannot open timings file %s\n", timings_path);
        gr_stats_free(&stats); gr_engine_free(&engine);
        return 2;
    }

    int rss_before = gr_read_vm_rss_kb();
    int total_calls = warmup + count;
    int64_t *durations = (int64_t *)malloc((size_t)count * sizeof(*durations));
    if (!durations) {
        if (timings) fclose(timings);
        gr_stats_free(&stats); gr_engine_free(&engine);
        return 5;
    }
    int recorded = 0;
    int64_t checksum = 0;
    int64_t records_per_call = 0;
    int rss_after_load = gr_read_vm_rss_kb();

    for (int call = 0; call < total_calls; call++) {
        gr_stats_reset(&stats);
        int64_t started = gr_now_ns();
        if (core_protocol) {
            status = gr_core_reduce(&engine, core_records, core_count, &stats, use_naive);
        } else {
            status = use_naive
                ? gr_engine_process_naive(&engine, records_path, &stats, NULL)
                : gr_engine_process_fast(&engine, records_path, &stats, NULL);
        }
        int64_t elapsed = gr_now_ns() - started;
        if (status != GR_OK) {
            fprintf(stderr, "error: bench processing failed: %s\n", gr_status_str(status));
            free(durations);
            if (timings) fclose(timings);
            gr_stats_free(&stats); gr_engine_free(&engine);
            return 1;
        }
        records_per_call = stats.record_count;
        checksum += stats.record_count + (int64_t)(stats.sum_weight[0] * 1000.0);
        if (call >= warmup) {
            durations[recorded++] = elapsed;
            if (timings) fprintf(timings, "{\"i\":%d,\"elapsed_ns\":%lld}\n",
                                 recorded - 1, (long long)elapsed);
        }
    }
    if (timings) fclose(timings);
    free(core_records);

    int rss_after = gr_read_vm_rss_kb();
    int hwm = gr_read_vm_hwm_kb();

    int64_t *sorted = (int64_t *)malloc((size_t)count * sizeof(*sorted));
    if (!sorted) { free(durations); gr_stats_free(&stats); gr_engine_free(&engine); return 5; }
    memcpy(sorted, durations, (size_t)count * sizeof(*sorted));
    qsort(sorted, (size_t)count, sizeof(*sorted), compare_int64);

    int64_t sum = 0;
    for (int i = 0; i < count; i++) sum += sorted[i];
    int64_t median = (count % 2 == 1) ? sorted[count / 2]
                                      : (sorted[count / 2 - 1] + sorted[count / 2]) / 2;
    int p95_index = (int)ceil(0.95 * count) - 1;
    if (p95_index < 0) p95_index = 0;
    if (p95_index >= count) p95_index = count - 1;
    int64_t p95 = sorted[p95_index];
    int64_t maximum = sorted[count - 1];
    int64_t minimum = sorted[0];
    double median_seconds = (double)median / 1e9;
    double throughput = median_seconds > 0.0 ? (double)records_per_call / median_seconds : 0.0;

    printf("{\"ok\":true,\"mode\":\"%s\",\"warmup\":%d,\"calls\":%d,"
           "\"protocol\":\"%s\",\"records_per_call\":%lld,\"median_ns\":%lld,\"p95_ns\":%lld,"
           "\"max_ns\":%lld,\"min_ns\":%lld,\"mean_ns\":%lld,"
           "\"p95_median_ratio\":%.6f,\"max_median_ratio\":%.6f,"
           "\"throughput_rec_s_median\":%.3f,\"rss_kb_before\":%d,\"rss_kb_after\":%d,"
           "\"hwm_kb\":%d,\"rss_kb_after_load\":%d,\"checksum\":%lld}\n",
           use_naive ? "naive" : "fast", warmup, count,
           core_protocol ? "core-decoded-once" : "file-stream-per-call",
           (long long)records_per_call,
           (long long)median, (long long)p95, (long long)maximum, (long long)minimum,
           (long long)(sum / count),
           median ? (double)p95 / (double)median : 0.0,
           median ? (double)maximum / (double)median : 0.0,
           throughput, rss_before, rss_after, hwm, rss_after_load, (long long)checksum);

    free(sorted);
    free(durations);
    gr_stats_free(&stats);
    gr_engine_free(&engine);
    return 0;
}

static int run_merge(int argc, char **argv) {
    const char *rules_path = option_value(argc, argv, "--rules");
    const char *result_path = option_value(argc, argv, "--result");
    const char *batch_id = option_value(argc, argv, "--batch-id");
    const char *inputs_csv = option_value(argc, argv, "--inputs");
    if (!rules_path || !result_path) {
        fputs("error: --rules and --result are required\n", stderr);
        return 2;
    }

    const char *inputs[256];
    size_t input_count = 0;
    for (int i = 1; i < argc && input_count < 256; i++) {
        if (strcmp(argv[i], "--input") == 0 && i + 1 < argc) {
            inputs[input_count++] = argv[++i];
        } else if (strncmp(argv[i], "--input=", 8) == 0) {
            inputs[input_count++] = argv[i] + 8;
        }
    }
    if (inputs_csv) {
        char *csv = strdup(inputs_csv);
        if (!csv) return 5;
        char *token = strtok(csv, ",");
        while (token && input_count < 256) {
            inputs[input_count++] = token;
            token = strtok(NULL, ",");
        }
        /* csv 字符串在 gr_merge_result_files 调用期间必须存活；调用后释放。 */
        gr_status status = gr_merge_result_files(inputs, input_count, rules_path,
                                                  result_path, batch_id ? batch_id : "");
        free(csv);
        if (status != GR_OK) {
            fprintf(stderr, "error: merge failed: %s\n", gr_status_str(status));
            return 1;
        }
        printf("{\"ok\":true,\"merged_inputs\":%zu,\"result\":\"%s\"}\n", input_count, result_path);
        return 0;
    }
    if (input_count == 0) {
        fputs("error: at least one --input CHUNK.json is required\n", stderr);
        return 2;
    }
    gr_status status = gr_merge_result_files(inputs, input_count, rules_path,
                                              result_path, batch_id ? batch_id : "");
    if (status != GR_OK) {
        fprintf(stderr, "error: merge failed: %s\n", gr_status_str(status));
        return 1;
    }
    printf("{\"ok\":true,\"merged_inputs\":%zu,\"result\":\"%s\"}\n", input_count, result_path);
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2 || option_present(argc, argv, "--help") || option_present(argc, argv, "-h")) {
        usage();
        return argc < 2 ? 2 : 0;
    }
    if (strcmp(argv[1], "version") == 0) {
        printf("glacier-reduce %s (C11)\n", GLACIER_VERSION);
        return 0;
    }
    if (strcmp(argv[1], "process") == 0) return run_process(argc - 1, argv + 1);
    if (strcmp(argv[1], "bench") == 0) return run_bench(argc - 1, argv + 1);
    if (strcmp(argv[1], "merge") == 0) return run_merge(argc - 1, argv + 1);
    fprintf(stderr, "error: unknown subcommand '%s'\n", argv[1]);
    usage();
    return 2;
}
