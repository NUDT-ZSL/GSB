#include "glacier_reduce.h"
#include "json_min.h"

#include <ctype.h>
#include <math.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

const char *gr_status_str(gr_status status) {
    switch (status) {
        case GR_OK: return "ok";
        case GR_ERR_ARG: return "bad argument";
        case GR_ERR_IO: return "i/o error";
        case GR_ERR_PARSE: return "parse error";
        case GR_ERR_CONFIG: return "configuration error";
        case GR_ERR_NOMEM: return "out of memory";
        default: return "unknown error";
    }
}

void gr_engine_init(gr_engine *engine) {
    memset(engine, 0, sizeof(*engine));
    engine->rules.matched_factor = 1.0;
    engine->rules.mismatch_factor = 0.0;
    engine->rules.min_effective_samples = 3;
}

void gr_engine_free(gr_engine *engine) {
    if (!engine) return;
    for (size_t i = 0; i < engine->segment_count; i++) {
        free(engine->segments[i].id);
        free(engine->segments[i].name);
    }
    free(engine->segments);
    free(engine->sorted_order);
    free(engine->sorted_starts);
    memset(engine, 0, sizeof(*engine));
}

void gr_engine_use_default_rules(gr_engine *engine) {
    engine->rules.matched_factor = 1.0;
    engine->rules.mismatch_factor = 0.0;
    engine->rules.min_effective_samples = 3;
    engine->rules_loaded = 1;
}

gr_status gr_engine_load_rules(gr_engine *engine, const char *rules_path) {
    char error[256] = {0};
    j_value *root = j_parse_file(rules_path, error, sizeof(error));
    if (!root) return GR_ERR_CONFIG;
    engine->rules.matched_factor = j_get_number(root, "matched_factor", 1.0);
    engine->rules.mismatch_factor = j_get_number(root, "mismatch_factor", 0.0);
    engine->rules.min_effective_samples = (int)j_get_int(root, "min_effective_samples", 3);
    engine->rules_loaded = 1;
    j_free(root);
    return GR_OK;
}

typedef struct {
    int64_t start;
    int index;
} sort_entry;

static int sort_entry_cmp(const void *left, const void *right) {
    const sort_entry *a = (const sort_entry *)left;
    const sort_entry *b = (const sort_entry *)right;
    if (a->start < b->start) return -1;
    if (a->start > b->start) return 1;
    return a->index - b->index;
}

gr_status gr_engine_load_windows(gr_engine *engine, const char *windows_path) {
    char error[256] = {0};
    j_value *root = j_parse_file(windows_path, error, sizeof(error));
    if (!root) return GR_ERR_CONFIG;
    const j_value *segments = j_obj_get(root, "segments");
    if (!segments || segments->type != J_ARR || segments->item_count == 0) {
        j_free(root);
        return GR_ERR_CONFIG;
    }

    size_t count = segments->item_count;
    gr_segment *list = (gr_segment *)calloc(count, sizeof(*list));
    int *order = (int *)malloc(count * sizeof(*order));
    int64_t *starts = (int64_t *)malloc(count * sizeof(*starts));
    sort_entry *entries = (sort_entry *)malloc(count * sizeof(*entries));
    if (!list || !order || !starts || !entries) {
        free(list); free(order); free(starts); free(entries); j_free(root);
        return GR_ERR_NOMEM;
    }

    for (size_t i = 0; i < count; i++) {
        const j_value *item = segments->items[i];
        if (!item || item->type != J_OBJ) {
            free(list); free(order); free(starts); free(entries); j_free(root);
            return GR_ERR_CONFIG;
        }
        const char *id = j_get_string(item, "id", "");
        const char *name = j_get_string(item, "name", "");
        list[i].id = strdup(id ? id : "");
        list[i].name = strdup(name ? name : "");
        list[i].start = j_get_int(item, "start", 0);
        list[i].end = j_get_int(item, "end", 0);
        if (!list[i].id || !list[i].name) {
            for (size_t j = 0; j <= i; j++) { free(list[j].id); free(list[j].name); }
            free(list); free(order); free(starts); free(entries); j_free(root);
            return GR_ERR_NOMEM;
        }
        entries[i].start = list[i].start;
        entries[i].index = (int)i;
    }
    qsort(entries, count, sizeof(*entries), sort_entry_cmp);
    for (size_t i = 0; i < count; i++) {
        order[i] = entries[i].index;
        starts[i] = list[order[i]].start;
    }
    free(entries);
    j_free(root);

    gr_engine_free(engine);
    engine->segments = list;
    engine->segment_count = count;
    engine->sorted_order = order;
    engine->sorted_starts = starts;
    engine->windows_loaded = 1;
    return GR_OK;
}

void gr_stats_init(gr_stats *stats, size_t segment_count) {
    memset(stats, 0, sizeof(*stats));
    stats->segment_count = segment_count;
    stats->assigned_counts = (int *)calloc(segment_count, sizeof(int));
    stats->effective_counts = (int *)calloc(segment_count, sizeof(int));
    stats->sum_weight = (double *)calloc(segment_count, sizeof(double));
    stats->sum_weighted_rate = (double *)calloc(segment_count, sizeof(double));
    stats->rates = (double *)malloc(segment_count * sizeof(double));
    if (stats->rates) for (size_t i = 0; i < segment_count; i++) stats->rates[i] = NAN;
}

void gr_stats_free(gr_stats *stats) {
    if (!stats) return;
    free(stats->assigned_counts);
    free(stats->effective_counts);
    free(stats->sum_weight);
    free(stats->sum_weighted_rate);
    free(stats->rates);
    memset(stats, 0, sizeof(*stats));
}

void gr_stats_reset(gr_stats *stats) {
    stats->record_count = 0;
    stats->assigned_total = 0;
    stats->unassigned_count = 0;
    if (stats->assigned_counts) memset(stats->assigned_counts, 0, sizeof(int) * stats->segment_count);
    if (stats->effective_counts) memset(stats->effective_counts, 0, sizeof(int) * stats->segment_count);
    if (stats->sum_weight) memset(stats->sum_weight, 0, sizeof(double) * stats->segment_count);
    if (stats->sum_weighted_rate) memset(stats->sum_weighted_rate, 0, sizeof(double) * stats->segment_count);
    if (stats->rates) for (size_t i = 0; i < stats->segment_count; i++) stats->rates[i] = NAN;
}

/* ---- 记录行快速解析（扁平 JSON，热路径不做 DOM/逐行 malloc） ---- */

typedef struct {
    char id[96];
    int64_t start;
    double displacement;
    int64_t span_s;
    int64_t obs_freq;
    int mismatch;
} gr_record;

static int extract_json_string(const char *value, char *destination, size_t destination_size) {
    if (!value || *value != '"' || destination_size == 0) return -1;
    value++;
    size_t output_length = 0;
    while (*value && *value != '"') {
        char ch = *value++;
        if (ch == '\\' && *value) {
            char escape = *value++;
            switch (escape) {
                case '"': ch = '"'; break;
                case '\\': ch = '\\'; break;
                case '/': ch = '/'; break;
                case 'n': ch = '\n'; break;
                case 't': ch = '\t'; break;
                case 'r': ch = '\r'; break;
                case 'b': ch = '\b'; break;
                case 'f': ch = '\f'; break;
                default: ch = escape; break;
            }
        }
        if (output_length + 1 >= destination_size) return -1;
        destination[output_length++] = ch;
    }
    if (*value != '"') return -1;
    destination[output_length] = '\0';
    return 0;
}

/*
 * 朴素基准的逐条解码：对每条记录行做通用 JSON DOM 解析（逐字段取值、逐行释放），
 * 不使用专用单遍扫描器；配合 locate_naive 的逐窗口线性扫描，构成题面定义的
 * “仅做逐条权重判定与累加”的朴素实现。
 */
static int parse_record_naive_dom(const char *line, size_t length, gr_record *record) {
    memset(record, 0, sizeof(*record));
    char error[256] = {0};
    j_value *root = j_parse_buffer(line, length, error, sizeof(error));
    if (!root || root->type != J_OBJ) {
        j_free(root);
        return -1;
    }
    const char *id = j_get_string(root, "id", "");
    if (!id || id[0] == '\0' || strlen(id) >= sizeof(record->id)) {
        j_free(root);
        return -1;
    }
    memcpy(record->id, id, strlen(id) + 1);
    record->start = j_get_int(root, "start", 0);
    record->displacement = j_get_number(root, "displacement_m", 0.0);
    record->span_s = j_get_int(root, "span_s", 0);
    record->obs_freq = j_get_int(root, "obs_freq", 0);
    record->mismatch = (int)j_get_int(root, "mismatch", 0);
    j_free(root);
    if (record->span_s <= 0 || record->obs_freq < 0) return -1;
    return 0;
}

/* 跳过一个 JSON 字符串值（p 指向开引号），返回闭引号之后的位置。 */
static const char *skip_json_string(const char *p, const char *end) {
    if (p >= end || *p != '"') return p;
    p++;
    while (p < end && *p != '"') {
        if (*p == '\\' && p + 1 < end) p++;
        p++;
    }
    if (p < end) p++;
    return p;
}

/*
 * 快速单遍顺序解析器：沿行依次解析 “键:值”，只对固定口径字段做数值转换，
 * 未知可选字段直接跳过；不做逐字段整行搜索、不做逐行堆分配。
 * 适用于 SPEC 第 3 节定义的扁平 JSONL 记录（键顺序任意）。
 */
static int parse_record_fast(const char *line, size_t length, gr_record *record) {
    memset(record, 0, sizeof(*record));
    const char *p = line;
    const char *end = line + length;
    char *num_end = NULL;
    int seen = 0;

    while (p < end && *p != '{') p++;
    if (p >= end) return -1;
    p++;

    while (p < end) {
        while (p < end && (*p == ',' || *p == ' ' || *p == '\t' || *p == '\n' ||
                           *p == '\r' || *p == ':')) {
            p++;
        }
        if (p >= end || *p == '}') break;
        if (*p != '"') return -1;

        const char *key_start = p + 1;
        const char *key_end = key_start;
        while (key_end < end && *key_end != '"') key_end++;
        if (key_end >= end) return -1;
        size_t key_length = (size_t)(key_end - key_start);
        const char *key = key_start;
        p = key_end + 1;

        while (p < end && (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')) p++;
        if (p >= end || *p != ':') return -1;
        p++;
        while (p < end && (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')) p++;
        if (p >= end) return -1;

        if (key_length == 2 && memcmp(key, "id", 2) == 0) {
            if (extract_json_string(p, record->id, sizeof(record->id)) != 0) return -1;
            p = skip_json_string(p, end);
            seen |= 1 << 0;
        } else if (key_length == 5 && memcmp(key, "start", 5) == 0) {
            record->start = strtoll(p, &num_end, 10);
            p = num_end;
            seen |= 1 << 1;
        } else if (key_length == 14 && memcmp(key, "displacement_m", 14) == 0) {
            record->displacement = strtod(p, &num_end);
            p = num_end;
            seen |= 1 << 2;
        } else if (key_length == 6 && memcmp(key, "span_s", 6) == 0) {
            record->span_s = strtoll(p, &num_end, 10);
            p = num_end;
            seen |= 1 << 3;
        } else if (key_length == 8 && memcmp(key, "obs_freq", 8) == 0) {
            record->obs_freq = strtoll(p, &num_end, 10);
            p = num_end;
            seen |= 1 << 4;
        } else if (key_length == 8 && memcmp(key, "mismatch", 8) == 0) {
            record->mismatch = (int)strtoll(p, &num_end, 10);
            p = num_end;
            seen |= 1 << 5;
        } else if (*p == '"') {
            p = skip_json_string(p, end);
        } else {
            while (p < end && *p != ',' && *p != '}') p++;
        }
    }

    if (seen != 0x3F) return -1;
    if (record->span_s <= 0 || record->obs_freq < 0) return -1;
    return 0;
}

static int locate_fast(const gr_engine *engine, int64_t timestamp) {
    size_t low = 0;
    size_t high = engine->segment_count;
    while (low < high) {
        size_t middle = low + (high - low) / 2;
        if (engine->sorted_starts[middle] <= timestamp) low = middle + 1;
        else high = middle;
    }
    if (low == 0) return -1;
    int index = engine->sorted_order[low - 1];
    if (timestamp < engine->segments[index].end) return index;
    return -1;
}

static int locate_naive(const gr_engine *engine, int64_t timestamp) {
    for (size_t i = 0; i < engine->segment_count; i++) {
        const gr_segment *segment = &engine->segments[i];
        if (timestamp >= segment->start && timestamp < segment->end) return (int)i;
    }
    return -1;
}

static void finalize_rates(const gr_engine *engine, gr_stats *stats) {
    for (size_t i = 0; i < engine->segment_count; i++) {
        if (stats->sum_weight[i] > 0.0) {
            stats->rates[i] = stats->sum_weighted_rate[i] / stats->sum_weight[i];
        } else {
            stats->rates[i] = NAN;
        }
    }
}

static gr_status process_records(gr_engine *engine, const char *records_path,
                                 gr_stats *stats, FILE *assign_fp, int naive) {
    if (!engine || !engine->windows_loaded || !engine->rules_loaded || !stats) return GR_ERR_ARG;
    FILE *file = fopen(records_path, "rb");
    if (!file) return GR_ERR_IO;

    char *line = NULL;
    size_t capacity = 0;
    ssize_t line_length;
    while ((line_length = getline(&line, &capacity, file)) >= 0) {
        if (line_length == 0) continue;
        gr_record record;
        int parse_ok = naive ? parse_record_naive_dom(line, (size_t)line_length, &record)
                              : parse_record_fast(line, (size_t)line_length, &record);
        if (parse_ok != 0) {
            free(line);
            fclose(file);
            return GR_ERR_PARSE;
        }
        stats->record_count++;
        int section = naive ? locate_naive(engine, record.start)
                            : locate_fast(engine, record.start);
        if (assign_fp) {
            if (section < 0) {
                fprintf(assign_fp, "{\"id\":\"%s\",\"section_id\":null}\n", record.id);
            } else {
                fprintf(assign_fp, "{\"id\":\"%s\",\"section_id\":\"%s\"}\n",
                        record.id, engine->segments[section].id);
            }
        }
        if (section < 0) {
            stats->unassigned_count++;
            continue;
        }
        stats->assigned_total++;
        stats->assigned_counts[section]++;

        double quality = record.mismatch ? engine->rules.mismatch_factor
                                         : engine->rules.matched_factor;
        double weight = (double)record.obs_freq * quality;
        if (weight > 0.0) {
            double rate = record.displacement * 86400.0 / (double)record.span_s;
            stats->effective_counts[section]++;
            stats->sum_weight[section] += weight;
            stats->sum_weighted_rate[section] += weight * rate;
        }
    }
    free(line);
    if (ferror(file)) {
        fclose(file);
        return GR_ERR_IO;
    }
    fclose(file);
    finalize_rates(engine, stats);
    return GR_OK;
}

gr_status gr_engine_process_fast(gr_engine *engine, const char *records_path,
                               gr_stats *stats, FILE *assign_fp) {
    return process_records(engine, records_path, stats, assign_fp, 0);
}

gr_status gr_engine_process_naive(gr_engine *engine, const char *records_path,
                                  gr_stats *stats, FILE *assign_fp) {
    return process_records(engine, records_path, stats, assign_fp, 1);
}

gr_status gr_load_core_records(const char *records_path, gr_core_record **records_out,
                                size_t *count_out) {
    if (!records_path || !records_out || !count_out) return GR_ERR_ARG;
    FILE *file = fopen(records_path, "rb");
    if (!file) return GR_ERR_IO;

    size_t capacity = 1024;
    size_t count = 0;
    gr_core_record *records = (gr_core_record *)malloc(capacity * sizeof(*records));
    if (!records) { fclose(file); return GR_ERR_NOMEM; }

    char *line = NULL;
    size_t line_capacity = 0;
    ssize_t line_length;
    while ((line_length = getline(&line, &line_capacity, file)) >= 0) {
        if (line_length == 0) continue;
        gr_record parsed;
        if (parse_record_fast(line, (size_t)line_length, &parsed) != 0) {
            free(line);
            free(records);
            fclose(file);
            return GR_ERR_PARSE;
        }
        if (count == capacity) {
            capacity *= 2;
            gr_core_record *grown = (gr_core_record *)realloc(records, capacity * sizeof(*grown));
            if (!grown) { free(line); free(records); fclose(file); return GR_ERR_NOMEM; }
            records = grown;
        }
        records[count].start = parsed.start;
        records[count].displacement_m = parsed.displacement;
        records[count].span_s = parsed.span_s;
        records[count].obs_freq = parsed.obs_freq;
        records[count].mismatch = parsed.mismatch;
        count++;
    }
    free(line);
    fclose(file);
    *records_out = records;
    *count_out = count;
    return GR_OK;
}

gr_status gr_core_reduce(gr_engine *engine, const gr_core_record *records, size_t count,
                        gr_stats *stats, int naive) {
    if (!engine || !engine->windows_loaded || !engine->rules_loaded || !stats || !records) {
        return GR_ERR_ARG;
    }
    for (size_t i = 0; i < count; i++) {
        const gr_core_record *record = &records[i];
        stats->record_count++;
        int section = naive ? locate_naive(engine, record->start)
                            : locate_fast(engine, record->start);
        if (section < 0) {
            stats->unassigned_count++;
            continue;
        }
        stats->assigned_total++;
        stats->assigned_counts[section]++;

        double quality = record->mismatch ? engine->rules.mismatch_factor
                                          : engine->rules.matched_factor;
        double weight = (double)record->obs_freq * quality;
        if (weight > 0.0) {
            double rate = record->displacement_m * 86400.0 / (double)record->span_s;
            stats->effective_counts[section]++;
            stats->sum_weight[section] += weight;
            stats->sum_weighted_rate[section] += weight * rate;
        }
    }
    finalize_rates(engine, stats);
    return GR_OK;
}

int gr_section_flags(const gr_engine *engine, const gr_stats *stats, size_t section,
                    const char **flags_out, int max_flags) {
    int count = 0;
    if (stats->sum_weight[section] <= 0.0) {
        if (count < max_flags) flags_out[count++] = "all_zero_weight";
    }
    if (stats->effective_counts[section] == 1) {
        if (count < max_flags) flags_out[count++] = "single_effective";
    }
    if (stats->effective_counts[section] < engine->rules.min_effective_samples) {
        if (count < max_flags) flags_out[count++] = "insufficient_coverage";
    }
    return count;
}

const char *gr_section_status(const gr_engine *engine, const gr_stats *stats, size_t section) {
    if (stats->sum_weight[section] <= 0.0) return "all_zero_weight";
    if (stats->effective_counts[section] == 1) return "single_effective";
    if (stats->effective_counts[section] < engine->rules.min_effective_samples) {
        return "insufficient_coverage";
    }
    return "published";
}

static void write_json_string(FILE *file, const char *value) {
    fputc('"', file);
    for (const unsigned char *p = (const unsigned char *)value; *p; p++) {
        switch (*p) {
            case '"': fputs("\\\"", file); break;
            case '\\': fputs("\\\\", file); break;
            case '\n': fputs("\\n", file); break;
            case '\r': fputs("\\r", file); break;
            case '\t': fputs("\\t", file); break;
            default:
                if (*p < 0x20) fprintf(file, "\\u%04x", *p);
                else fputc((int)*p, file);
        }
    }
    fputc('"', file);
}

gr_status gr_write_result_json(const gr_engine *engine, const gr_stats *stats,
                               const char *batch_id, const char *kernel_name,
                               const char *result_path) {
    if (!engine || !stats || !result_path) return GR_ERR_ARG;
    FILE *file = fopen(result_path, "wb");
    if (!file) return GR_ERR_IO;

    fprintf(file, "{\n  \"schema\": \"%s\",\n", GLACIER_RESULT_SCHEMA);
    fputs("  \"batch_id\": ", file);
    write_json_string(file, batch_id ? batch_id : "");
    fputs(",\n  \"kernel\": ", file);
    write_json_string(file, kernel_name ? kernel_name : "fast");
    fputs(",\n  \"boundary_rule\": \"half_open_[start,end)\",\n", file);
    fputs("  \"time_unit\": \"epoch_seconds\",\n", file);
    fprintf(file, "  \"record_count\": %lld,\n", (long long)stats->record_count);
    fprintf(file, "  \"assigned_count_total\": %lld,\n", (long long)stats->assigned_total);
    fprintf(file, "  \"unassigned_count\": %lld,\n", (long long)stats->unassigned_count);
    fprintf(file, "  \"min_effective_samples\": %d,\n", engine->rules.min_effective_samples);
    fputs("  \"sections\": [", file);

    for (size_t i = 0; i < engine->segment_count; i++) {
        const gr_segment *segment = &engine->segments[i];
        fputs(i == 0 ? "\n" : ",\n", file);
        fputs("    {\n", file);
        fprintf(file, "      \"index\": %zu,\n", i);
        fputs("      \"id\": ", file);
        write_json_string(file, segment->id);
        fputs(",\n      \"name\": ", file);
        write_json_string(file, segment->name);
        fprintf(file, ",\n      \"start\": %lld,\n", (long long)segment->start);
        fprintf(file, "      \"end\": %lld,\n", (long long)segment->end);
        fprintf(file, "      \"assigned_count\": %d,\n", stats->assigned_counts[i]);
        fprintf(file, "      \"effective_count\": %d,\n", stats->effective_counts[i]);
        fprintf(file, "      \"sum_weight\": %.17g,\n", stats->sum_weight[i]);
        fprintf(file, "      \"sum_weighted_rate\": %.17g,\n", stats->sum_weighted_rate[i]);
        if (isnan(stats->rates[i])) fputs("      \"rate_m_per_day\": null,\n", file);
        else fprintf(file, "      \"rate_m_per_day\": %.17g,\n", stats->rates[i]);

        const char *flags[4];
        int flag_count = gr_section_flags(engine, stats, i, flags, 4);
        fputs("      \"flags\": [", file);
        for (int f = 0; f < flag_count; f++) {
            if (f) fputs(", ", file);
            write_json_string(file, flags[f]);
        }
        fputs("],\n", file);
        fputs("      \"status\": ", file);
        write_json_string(file, gr_section_status(engine, stats, i));
        fputc('\n', file);
        fputs("    }", file);
    }
    fputs("\n  ]\n}\n", file);

    if (fclose(file) != 0) return GR_ERR_IO;
    return GR_OK;
}

static int find_segment_index(const gr_engine *engine, const char *id) {
    for (size_t i = 0; i < engine->segment_count; i++) {
        if (strcmp(engine->segments[i].id, id) == 0) return (int)i;
    }
    return -1;
}

gr_status gr_merge_result_files(const char *const *input_paths, size_t input_count,
                                 const char *rules_path, const char *output_path,
                                 const char *batch_id) {
    if (!input_paths || input_count == 0 || !output_path) return GR_ERR_ARG;
    gr_engine engine;
    gr_engine_init(&engine);
    gr_status status = gr_engine_load_rules(&engine, rules_path);
    if (status != GR_OK) { gr_engine_free(&engine); return status; }

    /* 以第一个分片结果的区段清单作为规范顺序与窗口元数据。 */
    char error[256] = {0};
    j_value *first = j_parse_file(input_paths[0], error, sizeof(error));
    if (!first) { gr_engine_free(&engine); return GR_ERR_CONFIG; }
    const j_value *sections = j_obj_get(first, "sections");
    if (!sections || sections->type != J_ARR || sections->item_count == 0) {
        j_free(first); gr_engine_free(&engine); return GR_ERR_CONFIG;
    }
    size_t count = sections->item_count;
    engine.segments = (gr_segment *)calloc(count, sizeof(*engine.segments));
    if (!engine.segments) { j_free(first); gr_engine_free(&engine); return GR_ERR_NOMEM; }
    engine.segment_count = count;
    for (size_t i = 0; i < count; i++) {
        const j_value *item = sections->items[i];
        const char *id = j_get_string(item, "id", "");
        const char *name = j_get_string(item, "name", "");
        engine.segments[i].id = strdup(id ? id : "");
        engine.segments[i].name = strdup(name ? name : "");
        engine.segments[i].start = j_get_int(item, "start", 0);
        engine.segments[i].end = j_get_int(item, "end", 0);
        if (!engine.segments[i].id || !engine.segments[i].name) {
            j_free(first); gr_engine_free(&engine); return GR_ERR_NOMEM;
        }
    }
    engine.windows_loaded = 1;
    j_free(first);

    gr_stats stats;
    gr_stats_init(&stats, count);

    for (size_t input = 0; input < input_count; input++) {
        j_value *root = j_parse_file(input_paths[input], error, sizeof(error));
        if (!root) { gr_stats_free(&stats); gr_engine_free(&engine); return GR_ERR_CONFIG; }
        stats.record_count += j_get_int(root, "record_count", 0);
        stats.assigned_total += j_get_int(root, "assigned_count_total", 0);
        stats.unassigned_count += j_get_int(root, "unassigned_count", 0);
        const j_value *items = j_obj_get(root, "sections");
        if (items && items->type == J_ARR) {
            for (size_t i = 0; i < items->item_count; i++) {
                const j_value *section = items->items[i];
                const char *id = j_get_string(section, "id", "");
                int index = find_segment_index(&engine, id ? id : "");
                if (index < 0) {
                    j_free(root); gr_stats_free(&stats); gr_engine_free(&engine);
                    return GR_ERR_CONFIG;
                }
                stats.assigned_counts[index] += (int)j_get_int(section, "assigned_count", 0);
                stats.effective_counts[index] += (int)j_get_int(section, "effective_count", 0);
                stats.sum_weight[index] += j_get_number(section, "sum_weight", 0.0);
                stats.sum_weighted_rate[index] += j_get_number(section, "sum_weighted_rate", 0.0);
            }
        }
        j_free(root);
    }
    finalize_rates(&engine, &stats);
    status = gr_write_result_json(&engine, &stats, batch_id ? batch_id : "merged",
                                  "merge", output_path);
    gr_stats_free(&stats);
    gr_engine_free(&engine);
    return status;
}

int64_t gr_now_ns(void) {
    struct timespec timestamp;
    if (clock_gettime(CLOCK_MONOTONIC, &timestamp) != 0) return 0;
    return (int64_t)timestamp.tv_sec * 1000000000LL + timestamp.tv_nsec;
}

static int read_status_kb(const char *key) {
    FILE *file = fopen("/proc/self/status", "r");
    if (!file) return 0;
    char line[256];
    int value = 0;
    while (fgets(line, sizeof(line), file)) {
        if (strncmp(line, key, strlen(key)) == 0) {
            value = atoi(line + strlen(key));
            break;
        }
    }
    fclose(file);
    return value;
}

int gr_read_vm_hwm_kb(void) { return read_status_kb("VmHWM:"); }
int gr_read_vm_rss_kb(void) { return read_status_kb("VmRSS:"); }
