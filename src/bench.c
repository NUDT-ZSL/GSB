#include "tt_subtitle.h"
#include "json.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/resource.h>

static int64_t now_ns(void) {
    struct timespec value;
    clock_gettime(CLOCK_MONOTONIC, &value);
    return (int64_t)value.tv_sec * 1000000000LL + value.tv_nsec;
}

static long max_rss_kib(void) {
    struct rusage usage;
    if (getrusage(RUSAGE_SELF, &usage) != 0) return -1;
    return usage.ru_maxrss;
}

static int read_manifest_paths(const char *path, char ***paths, size_t *count) {
    FILE *file = fopen(path, "r");
    if (!file) {
        fprintf(stderr, "bench: cannot open manifest '%s'\n", path);
        return -1;
    }
    char *line = NULL;
    size_t capacity = 0;
    ssize_t length;
    *paths = NULL;
    *count = 0;
    while ((length = getline(&line, &capacity, file)) >= 0) {
        while (length > 0 && (line[length - 1] == '\n' || line[length - 1] == '\r'))
            line[--length] = '\0';
        char *begin = line;
        while (*begin == ' ' || *begin == '\t') ++begin;
        if (!*begin || *begin == '#') continue;
        char **new_paths = realloc(*paths, (*count + 1) * sizeof(*new_paths));
        if (!new_paths) {
            free(line);
            fclose(file);
            return -1;
        }
        *paths = new_paths;
        (*paths)[*count] = strdup(begin);
        ++*count;
    }
    free(line);
    fclose(file);
    return 0;
}

static int cmd_run(int argc, char **argv) {
    const char *manifest = NULL;
    const char *timings_path = NULL;
    const char *mode_text = "fast";
    size_t warmup = 16;
    size_t count = 3000;
    int cycle = 0;
    for (int index = 0; index < argc; ++index) {
        if (!strcmp(argv[index], "--manifest") && index + 1 < argc) manifest = argv[++index];
        else if (!strcmp(argv[index], "--timings") && index + 1 < argc) timings_path = argv[++index];
        else if (!strcmp(argv[index], "--mode") && index + 1 < argc) mode_text = argv[++index];
        else if (!strcmp(argv[index], "--warmup") && index + 1 < argc) warmup = (size_t)strtoull(argv[++index], NULL, 10);
        else if (!strcmp(argv[index], "--count") && index + 1 < argc) count = (size_t)strtoull(argv[++index], NULL, 10);
        else if (!strcmp(argv[index], "--cycle")) cycle = 1;
        else {
            fprintf(stderr, "bench: unknown or missing argument '%s'\n", argv[index]);
            return 2;
        }
    }
    if (!manifest || !timings_path) {
        fprintf(stderr, "bench run requires --manifest and --timings\n");
        return 2;
    }
    TtMode mode = !strcmp(mode_text, "naive") ? TT_MODE_NAIVE : TT_MODE_FAST;

    char **paths = NULL;
    size_t path_count = 0;
    if (read_manifest_paths(manifest, &paths, &path_count) != 0) return 1;
    if (path_count == 0) {
        fprintf(stderr, "bench: manifest has no batches\n");
        return 1;
    }
    size_t timed_count = cycle ? count : (count < path_count ? count : path_count);
    size_t warmup_count = warmup < path_count ? warmup : path_count;

    for (size_t index = 0; index < warmup_count; ++index) {
        char *error = NULL;
        TtResult *result = tt_process_path(paths[index], mode, &error);
        if (!result) {
            fprintf(stderr, "bench warmup failed for %s: %s\n", paths[index], error ? error : "?");
            free(error);
            for (size_t i = 0; i < path_count; ++i) free(paths[i]);
            free(paths);
            return 1;
        }
        char *json = tt_result_to_json(result);
        free(json);
        tt_result_free(result);
    }

    FILE *timings = fopen(timings_path, "w");
    if (!timings) {
        fprintf(stderr, "bench: cannot open timings '%s'\n", timings_path);
        for (size_t i = 0; i < path_count; ++i) free(paths[i]);
        free(paths);
        return 1;
    }

    int64_t total_ns = 0;
    size_t total_events = 0;
    int failed = 0;
    for (size_t index = 0; index < timed_count; ++index) {
        char *error = NULL;
        int64_t started = now_ns();
        size_t events = 0;
        size_t fragments = 0;
        size_t manifest_index = cycle ? index % path_count : index;
        const char *current_path = paths[manifest_index];
        if (mode == TT_MODE_NAIVE) {
            uint64_t checksum = 0;
            int rc = tt_naive_benchmark_path(current_path, &checksum, &events, &error);
            int64_t finished = now_ns();
            if (rc != 0) {
            fprintf(stderr, "bench naive batch %zu failed: %s\n", index, error ? error : "?");
                free(error);
                failed = 1;
                break;
            }
            int64_t elapsed = finished - started;
            total_ns += elapsed;
            total_events += events;
            char *quoted_path = tt_json_quote(current_path);
            fprintf(timings,
                    "{\"index\":%zu,\"path\":%s,\"events\":%zu,\"fragments\":0,"
                    "\"elapsed_ns\":%lld,\"checksum\":%llu}\n",
                    index, quoted_path ? quoted_path : "\"\"", events,
                    (long long)elapsed, (unsigned long long)checksum);
            free(quoted_path);
            continue;
        }
        TtResult *result = tt_process_path(current_path, TT_MODE_FAST, &error);
        if (!result) {
            fprintf(stderr, "bench batch %zu failed: %s\n", index, error ? error : "?");
            free(error);
            failed = 1;
            break;
        }
        int64_t finished = now_ns();
        char *json = tt_result_to_json(result);
        events = tt_result_input_events(result);
        fragments = tt_result_fragment_count(result);
        int64_t elapsed = finished - started;
        total_ns += elapsed;
        total_events += events;
        char *quoted_path = tt_json_quote(current_path);
        fprintf(timings,
                "{\"index\":%zu,\"path\":%s,\"events\":%zu,\"fragments\":%zu,"
                "\"elapsed_ns\":%lld}\n",
                index, quoted_path ? quoted_path : "\"\"", events, fragments,
                (long long)elapsed);
        free(quoted_path);
        free(json);
        tt_result_free(result);
    }
    fclose(timings);

    if (!failed) {
        printf("{\"command\":\"run\",\"mode\":\"%s\",\"batches\":%zu,"
               "\"events\":%zu,\"total_elapsed_ns\":%lld,\"max_rss_kib\":%ld,"
               "\"timings\":\"%s\"}\n",
               mode == TT_MODE_NAIVE ? "naive" : "fast", timed_count, total_events,
               (long long)total_ns, max_rss_kib(), timings_path);
    }
    for (size_t i = 0; i < path_count; ++i) free(paths[i]);
    free(paths);
    return failed;
}

static int cmd_repeat(int argc, char **argv) {
    const char *input = NULL;
    const char *timings_path = NULL;
    size_t count = 3000;
    for (int index = 0; index < argc; ++index) {
        if (!strcmp(argv[index], "--input") && index + 1 < argc) input = argv[++index];
        else if (!strcmp(argv[index], "--timings") && index + 1 < argc) timings_path = argv[++index];
        else if (!strcmp(argv[index], "--count") && index + 1 < argc) count = (size_t)strtoull(argv[++index], NULL, 10);
        else {
            fprintf(stderr, "bench repeat: unknown argument '%s'\n", argv[index]);
            return 2;
        }
    }
    if (!input) {
        fprintf(stderr, "bench repeat requires --input\n");
        return 2;
    }
    FILE *timings = timings_path ? fopen(timings_path, "w") : NULL;
    if (timings_path && !timings) {
        fprintf(stderr, "bench: cannot open timings '%s'\n", timings_path);
        return 1;
    }

    char *expected = NULL;
    size_t mismatches = 0;
    int64_t total_ns = 0;
    for (size_t index = 0; index < count; ++index) {
        char *error = NULL;
        int64_t started = now_ns();
        TtResult *result = tt_process_path(input, TT_MODE_FAST, &error);
        if (!result) {
            fprintf(stderr, "repeat iteration %zu failed: %s\n", index, error ? error : "?");
            free(error);
            if (timings) fclose(timings);
            free(expected);
            return 1;
        }
        char *json = tt_result_to_json(result);
        int64_t finished = now_ns();
        int64_t elapsed = finished - started;
        total_ns += elapsed;
        if (timings)
            fprintf(timings, "{\"index\":%zu,\"elapsed_ns\":%lld}\n", index, (long long)elapsed);
        if (index == 0) expected = json;
        else if (!json || strcmp(expected, json) != 0) ++mismatches;
        if (index != 0) free(json);
        tt_result_free(result);
    }
    if (timings) fclose(timings);
    printf("{\"command\":\"repeat\",\"input\":\"%s\",\"count\":%zu,"
           "\"mismatches\":%zu,\"total_elapsed_ns\":%lld,\"max_rss_kib\":%ld}\n",
           input, count, mismatches, (long long)total_ns, max_rss_kib());
    free(expected);
    return mismatches == 0 ? 0 : 1;
}

int main(int argc, char **argv) {
    if (argc < 2 || !strcmp(argv[1], "help")) {
        fputs("Usage: tt_bench run --manifest FILE --timings FILE [--mode fast|naive] [--warmup N] [--count N]\n", stdout);
        fputs("       tt_bench repeat --input FILE [--count N] [--timings FILE]\n", stdout);
        return argc < 2 ? 0 : 0;
    }
    if (!strcmp(argv[1], "run")) return cmd_run(argc - 2, argv + 2);
    if (!strcmp(argv[1], "repeat")) return cmd_repeat(argc - 2, argv + 2);
    fprintf(stderr, "tt_bench: unknown command '%s'\n", argv[1]);
    return 2;
}
