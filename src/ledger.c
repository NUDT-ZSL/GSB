#include "tt_subtitle.h"
#include "json.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int line_matches_filters(const char *line, size_t length,
                                const char *record_type,
                                const char *batch_id,
                                const char *fragment_id,
                                const char *event_id) {
    if (record_type && *record_type) {
        char *actual = NULL;
        if (tt_json_extract_string(line, length, "record_type", &actual) != 1 ||
            !actual || strcmp(actual, record_type) != 0) {
            free(actual);
            return 0;
        }
        free(actual);
    }
    if (batch_id && *batch_id) {
        char *actual = NULL;
        if (tt_json_extract_string(line, length, "batch_id", &actual) != 1 ||
            !actual || strcmp(actual, batch_id) != 0) {
            free(actual);
            return 0;
        }
        free(actual);
    }
    if (fragment_id && *fragment_id) {
        char *actual = NULL;
        if (tt_json_extract_string(line, length, "fragment_id", &actual) != 1 ||
            !actual || strcmp(actual, fragment_id) != 0) {
            free(actual);
            return 0;
        }
        free(actual);
    }
    if (event_id && *event_id) {
        char *actual = NULL;
        if (tt_json_extract_string(line, length, "event_id", &actual) != 1 ||
            !actual || strcmp(actual, event_id) != 0) {
            free(actual);
            return 0;
        }
        free(actual);
    }
    return 1;
}

int tt_ledger_read(const char *path,
                   const char *record_type,
                   const char *batch_id,
                   const char *fragment_id,
                   const char *event_id,
                   char **output,
                   char **error_message) {
    *output = NULL;
    FILE *input = fopen(path, "r");
    if (!input) {
        if (error_message) {
            int needed = snprintf(NULL, 0, "cannot open ledger '%s'", path);
            char *message = malloc((size_t)needed + 1);
            if (message) {
                snprintf(message, (size_t)needed + 1, "cannot open ledger '%s'", path);
                *error_message = message;
            }
        }
        return -1;
    }

    char *line = NULL;
    size_t capacity = 0;
    ssize_t length;
    char *buffer = NULL;
    size_t buffer_size = 0;
    FILE *output_stream = open_memstream(&buffer, &buffer_size);
    if (!output_stream) {
        fclose(input);
        return -1;
    }

    while ((length = getline(&line, &capacity, input)) >= 0) {
        while (length > 0 && (line[length - 1] == '\n' || line[length - 1] == '\r')) {
            line[--length] = '\0';
        }
        if (length == 0) continue;
        if (line_matches_filters(line, (size_t)length, record_type, batch_id,
                                 fragment_id, event_id)) {
            fputs(line, output_stream);
            fputc('\n', output_stream);
        }
    }

    free(line);
    if (ferror(input)) {
        fclose(input);
        fclose(output_stream);
        free(buffer);
        if (error_message) *error_message = strdup("error reading ledger");
        return -1;
    }
    fclose(input);
    if (fclose(output_stream) != 0) {
        free(buffer);
        return -1;
    }
    *output = buffer ? buffer : strdup("");
    return 0;
}
