#include "glacier_reduce.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* 统计 JSONL 行数；失败返回 -1。 */
static int count_lines(const char *path) {
    FILE *file = fopen(path, "rb");
    if (!file) return 0;
    int count = 0;
    int last_was_newline = 1;
    int ch;
    while ((ch = fgetc(file)) != EOF) {
        if (ch == '\n') { count++; last_was_newline = 1; }
        else last_was_newline = 0;
    }
    if (!last_was_newline && count >= 0) count++;
    fclose(file);
    return count;
}

/* 把文件内容按行读入数组（不含换行）。 */
static char **read_lines(const char *path, int *line_count) {
    FILE *file = fopen(path, "rb");
    if (!file) { *line_count = 0; return NULL; }
    int capacity = 64;
    int count = 0;
    char **lines = (char **)calloc((size_t)capacity, sizeof(*lines));
    char *line = NULL;
    size_t buffer_capacity = 0;
    ssize_t length;
    while ((length = getline(&line, &buffer_capacity, file)) >= 0) {
        while (length > 0 && (line[length - 1] == '\n' || line[length - 1] == '\r')) line[--length] = '\0';
        if (count == capacity) {
            capacity *= 2;
            char **grown = (char **)realloc(lines, (size_t)capacity * sizeof(*lines));
            if (!grown) { free(line); for (int i = 0; i < count; i++) free(lines[i]); free(lines); fclose(file); *line_count = 0; return NULL; }
            lines = grown;
        }
        lines[count++] = strdup(line);
    }
    free(line);
    fclose(file);
    *line_count = count;
    return lines;
}

gr_status gr_ledger_append(const char *ledger_path, const char *entry_json, int max_entries) {
    if (!ledger_path || !entry_json || max_entries < 1) return GR_ERR_ARG;

    FILE *append = fopen(ledger_path, "a");
    if (!append) return GR_ERR_IO;
    if (fputs(entry_json, append) == EOF || fputc('\n', append) == EOF) {
        fclose(append);
        return GR_ERR_IO;
    }
    if (fclose(append) != 0) return GR_ERR_IO;

    int total = count_lines(ledger_path);
    if (total <= max_entries) return GR_OK;

    int line_count = 0;
    char **lines = read_lines(ledger_path, &line_count);
    if (!lines) return GR_ERR_IO;
    int keep_from = line_count - max_entries;
    if (keep_from < 0) keep_from = 0;

    char tmp_path[4096];
    int written = snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", ledger_path);
    if (written <= 0 || (size_t)written >= sizeof(tmp_path)) {
        for (int i = 0; i < line_count; i++) free(lines[i]);
        free(lines);
        return GR_ERR_ARG;
    }
    FILE *tmp = fopen(tmp_path, "wb");
    if (!tmp) {
        for (int i = 0; i < line_count; i++) free(lines[i]);
        free(lines);
        return GR_ERR_IO;
    }
    for (int i = keep_from; i < line_count; i++) {
        if (fputs(lines[i], tmp) == EOF || fputc('\n', tmp) == EOF) {
            fclose(tmp);
            for (int j = 0; j < line_count; j++) free(lines[j]);
            free(lines);
            return GR_ERR_IO;
        }
    }
    if (fclose(tmp) != 0) {
        for (int i = 0; i < line_count; i++) free(lines[i]);
        free(lines);
        return GR_ERR_IO;
    }
    for (int i = 0; i < line_count; i++) free(lines[i]);
    free(lines);

    if (rename(tmp_path, ledger_path) != 0) return GR_ERR_IO;
    return GR_OK;
}
