#include "tt_subtitle.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>

static void print_usage(FILE *output) {
    fputs("ttsubtitle 1.0.0 - stable bilingual subtitle turn attribution kernel\n\n", output);
    fputs("Usage:\n", output);
    fputs("  ttsubtitle version\n", output);
    fputs("  ttsubtitle process --input BATCH.jsonl [--result RESULT.json] [--ledger LEDGER.jsonl] [--mode fast|naive]\n", output);
    fputs("  ttsubtitle process-manifest --manifest MANIFEST.txt --out-dir DIR [--ledger LEDGER.jsonl] [--mode fast|naive]\n", output);
    fputs("  ttsubtitle ledger-read --ledger LEDGER.jsonl [--type fragment|event] [--batch-id ID] [--fragment-id ID] [--event-id ID]\n", output);
}

static int mkdir_p(const char *path) {
    if (!path || !*path) return 0;
    char *copy = strdup(path);
    if (!copy) return -1;
    size_t length = strlen(copy);
    while (length > 1 && copy[length - 1] == '/') copy[--length] = '\0';
    for (char *cursor = copy + 1; *cursor; ++cursor) {
        if (*cursor == '/') {
            *cursor = '\0';
            if (mkdir(copy, 0755) != 0 && errno != EEXIST) {
                free(copy);
                return -1;
            }
            *cursor = '/';
        }
    }
    if (mkdir(copy, 0755) != 0 && errno != EEXIST) {
        free(copy);
        return -1;
    }
    free(copy);
    return 0;
}

static int ensure_parent_directory(const char *file_path) {
    const char *slash = strrchr(file_path, '/');
    if (!slash) return 0;
    char *parent = strndup(file_path, (size_t)(slash - file_path));
    if (!parent) return -1;
    int result = mkdir_p(parent);
    free(parent);
    return result;
}

static int read_manifest(const char *path, char ***paths, size_t *count) {
    FILE *file = fopen(path, "r");
    if (!file) {
        fprintf(stderr, "ttsubtitle: cannot open manifest '%s': %s\n", path, strerror(errno));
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
        char *end = line + length;
        while (end > begin && (end[-1] == ' ' || end[-1] == '\t')) --end;
        *end = '\0';
        char **new_paths = realloc(*paths, (*count + 1) * sizeof(*new_paths));
        if (!new_paths) {
            free(line);
            fclose(file);
            return -1;
        }
        *paths = new_paths;
        (*paths)[*count] = strdup(begin);
        if (!(*paths)[*count]) {
            free(line);
            fclose(file);
            return -1;
        }
        ++*count;
    }
    int read_failed = ferror(file);
    free(line);
    fclose(file);
    return read_failed ? -1 : 0;
}

static char *output_basename(const char *path) {
    const char *slash = strrchr(path, '/');
    const char *name = slash ? slash + 1 : path;
    char *result = strdup(name);
    if (!result) return NULL;
    size_t length = strlen(result);
    if (length > 6 && strcmp(result + length - 6, ".jsonl") == 0) result[length - 6] = '\0';
    else if (length > 5 && strcmp(result + length - 5, ".json") == 0) result[length - 5] = '\0';
    return result;
}

static TtMode parse_mode(const char *text) {
    return text && strcmp(text, "naive") == 0 ? TT_MODE_NAIVE : TT_MODE_FAST;
}

static int cmd_process(int argc, char **argv) {
    const char *input = NULL;
    const char *result_path = NULL;
    const char *ledger_path = NULL;
    const char *mode_text = "fast";
    for (int index = 0; index < argc; ++index) {
        if (!strcmp(argv[index], "--input") && index + 1 < argc) input = argv[++index];
        else if (!strcmp(argv[index], "--result") && index + 1 < argc) result_path = argv[++index];
        else if (!strcmp(argv[index], "--ledger") && index + 1 < argc) ledger_path = argv[++index];
        else if (!strcmp(argv[index], "--mode") && index + 1 < argc) mode_text = argv[++index];
        else {
            fprintf(stderr, "ttsubtitle: unknown or missing argument '%s'\n", argv[index]);
            print_usage(stderr);
            return 2;
        }
    }
    if (!input) {
        fprintf(stderr, "ttsubtitle: --input is required\n");
        print_usage(stderr);
        return 2;
    }

    char *error = NULL;
    TtResult *result = tt_process_path(input, parse_mode(mode_text), &error);
    if (!result) {
        fprintf(stderr, "ttsubtitle: %s\n", error ? error : "processing failed");
        free(error);
        return 1;
    }

    int exit_code = 0;
    if (result_path) {
        if (ensure_parent_directory(result_path) != 0 ||
            tt_result_write_json(result, result_path, &error) != 0) {
            fprintf(stderr, "ttsubtitle: %s\n", error ? error : "write failed");
            free(error);
            exit_code = 1;
        }
    } else {
        char *json = tt_result_to_json(result);
        if (!json) {
            fprintf(stderr, "ttsubtitle: serialization failed\n");
            exit_code = 1;
        } else {
            fputs(json, stdout);
            fputc('\n', stdout);
            free(json);
        }
    }

    if (exit_code == 0 && ledger_path) {
        if (ensure_parent_directory(ledger_path) != 0 ||
            tt_result_append_ledger(result, ledger_path, &error) != 0) {
            fprintf(stderr, "ttsubtitle: %s\n", error ? error : "ledger failed");
            free(error);
            exit_code = 1;
        }
    }
    tt_result_free(result);
    return exit_code;
}

static int cmd_process_manifest(int argc, char **argv) {
    const char *manifest_path = NULL;
    const char *output_directory = NULL;
    const char *ledger_path = NULL;
    const char *mode_text = "fast";
    for (int index = 0; index < argc; ++index) {
        if (!strcmp(argv[index], "--manifest") && index + 1 < argc) manifest_path = argv[++index];
        else if (!strcmp(argv[index], "--out-dir") && index + 1 < argc) output_directory = argv[++index];
        else if (!strcmp(argv[index], "--ledger") && index + 1 < argc) ledger_path = argv[++index];
        else if (!strcmp(argv[index], "--mode") && index + 1 < argc) mode_text = argv[++index];
        else {
            fprintf(stderr, "ttsubtitle: unknown or missing argument '%s'\n", argv[index]);
            print_usage(stderr);
            return 2;
        }
    }
    if (!manifest_path || !output_directory) {
        fprintf(stderr, "ttsubtitle: --manifest and --out-dir are required\n");
        print_usage(stderr);
        return 2;
    }
    if (mkdir_p(output_directory) != 0) {
        fprintf(stderr, "ttsubtitle: cannot create output directory '%s': %s\n",
                output_directory, strerror(errno));
        return 1;
    }

    char **paths = NULL;
    size_t count = 0;
    if (read_manifest(manifest_path, &paths, &count) != 0) return 1;
    TtMode mode = parse_mode(mode_text);
    int exit_code = 0;

    for (size_t index = 0; index < count; ++index) {
        char *error = NULL;
        TtResult *result = tt_process_path(paths[index], mode, &error);
        if (!result) {
            fprintf(stderr, "ttsubtitle: %s\n", error ? error : "processing failed");
            free(error);
            exit_code = 1;
            break;
        }
        char *base = output_basename(paths[index]);
        size_t path_length = strlen(output_directory) + 1 + strlen(base ? base : "batch") + 12;
        char *result_path = malloc(path_length);
        if (!result_path) {
            tt_result_free(result);
            free(base);
            exit_code = 1;
            break;
        }
        snprintf(result_path, path_length, "%s/%s.result.json", output_directory, base);
        if (tt_result_write_json(result, result_path, &error) != 0) {
            fprintf(stderr, "ttsubtitle: %s\n", error ? error : "write failed");
            free(error);
            free(result_path);
            free(base);
            tt_result_free(result);
            exit_code = 1;
            break;
        }
        if (ledger_path && tt_result_append_ledger(result, ledger_path, &error) != 0) {
            fprintf(stderr, "ttsubtitle: %s\n", error ? error : "ledger failed");
            free(error);
            free(result_path);
            free(base);
            tt_result_free(result);
            exit_code = 1;
            break;
        }
        printf("processed %zu/%zu %s -> %s\n", index + 1, count, paths[index], result_path);
        free(error);
        free(result_path);
        free(base);
        tt_result_free(result);
    }

    for (size_t index = 0; index < count; ++index) free(paths[index]);
    free(paths);
    return exit_code;
}

static int cmd_ledger_read(int argc, char **argv) {
    const char *ledger_path = NULL;
    const char *record_type = NULL;
    const char *batch_id = NULL;
    const char *fragment_id = NULL;
    const char *event_id = NULL;
    for (int index = 0; index < argc; ++index) {
        if (!strcmp(argv[index], "--ledger") && index + 1 < argc) ledger_path = argv[++index];
        else if (!strcmp(argv[index], "--type") && index + 1 < argc) record_type = argv[++index];
        else if (!strcmp(argv[index], "--batch-id") && index + 1 < argc) batch_id = argv[++index];
        else if (!strcmp(argv[index], "--fragment-id") && index + 1 < argc) fragment_id = argv[++index];
        else if (!strcmp(argv[index], "--event-id") && index + 1 < argc) event_id = argv[++index];
        else {
            fprintf(stderr, "ttsubtitle: unknown or missing argument '%s'\n", argv[index]);
            print_usage(stderr);
            return 2;
        }
    }
    if (!ledger_path) {
        fprintf(stderr, "ttsubtitle: --ledger is required\n");
        print_usage(stderr);
        return 2;
    }
    char *output = NULL;
    char *error = NULL;
    if (tt_ledger_read(ledger_path, record_type, batch_id, fragment_id, event_id,
                        &output, &error) != 0) {
        fprintf(stderr, "ttsubtitle: %s\n", error ? error : "ledger read failed");
        free(error);
        return 1;
    }
    fputs(output ? output : "", stdout);
    free(output);
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2 || !strcmp(argv[1], "help") || !strcmp(argv[1], "--help") ||
        !strcmp(argv[1], "-h")) {
        print_usage(stdout);
        return argc < 2 ? 0 : 0;
    }
    if (!strcmp(argv[1], "version") || !strcmp(argv[1], "--version")) {
        printf("ttsubtitle %s\n", tt_version());
        return 0;
    }
    if (!strcmp(argv[1], "process")) return cmd_process(argc - 2, argv + 2);
    if (!strcmp(argv[1], "process-manifest")) return cmd_process_manifest(argc - 2, argv + 2);
    if (!strcmp(argv[1], "ledger-read")) return cmd_ledger_read(argc - 2, argv + 2);
    fprintf(stderr, "ttsubtitle: unknown command '%s'\n", argv[1]);
    print_usage(stderr);
    return 2;
}
