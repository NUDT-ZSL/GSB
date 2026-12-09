/*
 * glacier_reduce.h - 冰川监测逐区段加权位移速率归约内核（C11，仅标准库）。
 *
 * 口径见 docs/SPEC.md：半开窗口 [start,end) 按记录起始时刻归属；
 * 权重 w = obs_freq * (mismatch ? mismatch_factor : matched_factor)；
 * 逐区段加权速率 R = sum(w*r) / sum(w)，r = displacement_m * 86400 / span_s。
 */
#ifndef GLACIER_REDUCE_H
#define GLACIER_REDUCE_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#define GLACIER_VERSION "1.0.0"
#define GLACIER_RESULT_SCHEMA "glacier-section-result-v1"
#define GLACIER_AUDIT_SCHEMA "glacier-audit-v1"

typedef enum {
    GR_OK = 0,
    GR_ERR_ARG = 1,
    GR_ERR_IO = 2,
    GR_ERR_PARSE = 3,
    GR_ERR_CONFIG = 4,
    GR_ERR_NOMEM = 5
} gr_status;

const char *gr_status_str(gr_status status);

typedef struct {
    char *id;
    char *name;
    int64_t start;
    int64_t end;
} gr_segment;

typedef struct {
    double matched_factor;
    double mismatch_factor;
    int min_effective_samples;
} gr_rules;

/* 引擎持有窗口与规则；可在同一进程内重复处理多个批次（bench/长驻调用）。 */
typedef struct {
    gr_segment *segments;      /* 按 windows.json 原顺序 */
    size_t segment_count;
    int *sorted_order;         /* 按 start 升序的区段下标 */
    int64_t *sorted_starts;    /* sorted_order 对应 start 的副本 */
    gr_rules rules;
    int windows_loaded;
    int rules_loaded;
} gr_engine;

typedef struct {
    size_t segment_count;
    int64_t record_count;
    int64_t assigned_total;
    int64_t unassigned_count;
    int *assigned_counts;      /* 长度 segment_count */
    int *effective_counts;
    double *sum_weight;        /* D_s */
    double *sum_weighted_rate; /* N_s */
    double *rates;             /* 结束后计算；D_s==0 时为 NaN */
} gr_stats;

void gr_engine_init(gr_engine *engine);
void gr_engine_free(gr_engine *engine);
gr_status gr_engine_load_windows(gr_engine *engine, const char *windows_path);
gr_status gr_engine_load_rules(gr_engine *engine, const char *rules_path);
void gr_engine_use_default_rules(gr_engine *engine);

void gr_stats_init(gr_stats *stats, size_t segment_count);
void gr_stats_free(gr_stats *stats);
void gr_stats_reset(gr_stats *stats);

/*
 * 流式处理 records.jsonl。assign_fp 非 NULL 时逐条写出归属 JSONL：
 * {"id":"...","section_id":"..."} 或 section_id 为 null。
 * fast：排序索引 + 二分定位；naive：逐窗口线性扫描的朴素基准。
 */
gr_status gr_engine_process_fast(gr_engine *engine, const char *records_path,
                                 gr_stats *stats, FILE *assign_fp);
gr_status gr_engine_process_naive(gr_engine *engine, const char *records_path,
                                   gr_stats *stats, FILE *assign_fp);

/*
 * 基准专用：把批次解码为紧凑记录数组（仅测量支架使用；交付的 process 路径始终流式）。
 * 每条记录 32 字节量级，不保存 id 等文本。
 */
typedef struct {
    int64_t start;
    double displacement_m;
    int64_t span_s;
    int64_t obs_freq;
    int mismatch;
} gr_core_record;

gr_status gr_load_core_records(const char *records_path, gr_core_record **records_out,
                                size_t *count_out);

/* 对已解码记录数组执行一次归约核心；naive=1 时用线性窗口扫描的逐条朴素实现。 */
gr_status gr_core_reduce(gr_engine *engine, const gr_core_record *records, size_t count,
                         gr_stats *stats, int naive);

/* 计算 rates 与标记；返回该区段应输出的 flags 数量，flag 字符串写入 flags_out（容量 max_flags）。 */
int gr_section_flags(const gr_engine *engine, const gr_stats *stats, size_t section,
                     const char **flags_out, int max_flags);
const char *gr_section_status(const gr_engine *engine, const gr_stats *stats, size_t section);

/* 将结果写成 GLACIER_RESULT_SCHEMA JSON（确定性字段顺序与全精度数字）。 */
gr_status gr_write_result_json(const gr_engine *engine, const gr_stats *stats,
                               const char *batch_id, const char *kernel_name,
                               const char *result_path);

/* 合并若干分片结果 JSON 的充分统计量，重算速率/标记后写出。 */
gr_status gr_merge_result_files(const char *const *input_paths, size_t input_count,
                                 const char *rules_path, const char *output_path,
                                 const char *batch_id);

/* 审计台账：追加一行 JSON；超过 max_entries 时仅保留最新 max_entries 行。 */
gr_status gr_ledger_append(const char *ledger_path, const char *entry_json, int max_entries);

/* 小工具：单调时钟纳秒、进程 VmHWM（KiB，失败返回 0）、文件 SHA-256 十六进制。 */
int64_t gr_now_ns(void);
int gr_read_vm_hwm_kb(void);
int gr_read_vm_rss_kb(void);
gr_status gr_sha256_file(const char *path, char hex_out[65]);

#endif /* GLACIER_REDUCE_H */
