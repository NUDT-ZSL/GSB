#include "gate_protocol.h"

#include <arpa/inet.h>
#include <errno.h>
#include <math.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    const char *host;
    uint16_t port;
    int connections;
    uint64_t duration_seconds;
    uint64_t seed;
    uint32_t ratio_basis_points;
    const char *csv_path;
    const char *summary_path;
    const char *label;
} ClientConfig;

typedef struct {
    int connection_id;
    int fd;
} WorkerArgument;

typedef struct {
    uint32_t seq;
    uint32_t connection_id;
    uint16_t operation;
    int verify_ok;
    int error_code;
    uint64_t start_wall_ns;
    uint64_t start_mono_ns;
    uint64_t end_mono_ns;
    uint32_t server_lock_wait_us;
    uint32_t server_work_us;
    uint16_t response_status;
} RequestRecord;

static FILE *g_csv_file = NULL;
static pthread_mutex_t g_csv_lock = PTHREAD_MUTEX_INITIALIZER;
static atomic_uint_fast32_t g_next_seq = 0;
static atomic_uint_fast64_t g_total_requests = 0;
static atomic_uint_fast64_t g_query_requests = 0;
static atomic_uint_fast64_t g_schedule_requests = 0;
static atomic_uint_fast64_t g_verified_responses = 0;
static atomic_uint_fast64_t g_mismatch_count = 0;
static atomic_uint_fast64_t g_reset_count = 0;
static atomic_uint_fast64_t g_interrupt_count = 0;
static uint64_t g_run_start_mono_ns = 0;
static uint64_t g_run_start_wall_ns = 0;
static const ClientConfig *g_active_config = NULL;

static uint64_t wall_now_ns(void)
{
    struct timespec now;
    clock_gettime(CLOCK_REALTIME, &now);
    return (uint64_t)now.tv_sec * 1000000000ULL + (uint64_t)now.tv_nsec;
}

static const char *error_name(int error_code)
{
    switch (error_code) {
    case 0:
        return "ok";
    case GATE_FRAME_EOF:
        return "peer_eof";
    case GATE_FRAME_ERROR:
        return "frame_error";
    case GATE_FRAME_PROTOCOL:
        return "protocol_error";
    case -100:
        return "send_failed";
    case -101:
        return "decode_failed";
    case -102:
        return "verify_failed";
    default:
        return "unknown";
    }
}

static void write_record(const RequestRecord *record)
{
    uint64_t latency_ns = record->end_mono_ns >= record->start_mono_ns
                              ? record->end_mono_ns - record->start_mono_ns
                              : 0;
    pthread_mutex_lock(&g_csv_lock);
    fprintf(g_csv_file,
            "%u,%u,%u,%s,%u,%llu,%llu,%llu,%llu,%u,%u,%u,%d,%s\n",
            record->seq, record->connection_id, record->operation,
            gate_operation_name(record->operation), record->seq,
            (unsigned long long)record->start_wall_ns,
            (unsigned long long)record->start_mono_ns,
            (unsigned long long)record->end_mono_ns,
            (unsigned long long)latency_ns,
            record->server_lock_wait_us, record->server_work_us,
            record->response_status, record->verify_ok ? 1 : 0,
            error_name(record->error_code));
    fflush(g_csv_file);
    pthread_mutex_unlock(&g_csv_lock);
}

static int verify_response(const GateRequest *request, const GateHeader *header,
                          const GateResponse *response)
{
    char expected_code[GATE_RESULT_CODE_BYTES];
    gate_expected_result_code(request, expected_code);
    if (header->message_type != GATE_MSG_RESPONSE || header->request_id != request->seq) {
        return 0;
    }
    if (response->seq != request->seq || response->op != request->op ||
        response->status != GATE_STATUS_OK || response->route_id != request->route_id ||
        response->nonce != request->nonce ||
        response->result_id != gate_expected_result_id(request)) {
        return 0;
    }
    if (memcmp(response->plate, request->plate, GATE_PLATE_BYTES) != 0) {
        return 0;
    }
    if (strncmp(response->result_code, expected_code, GATE_RESULT_CODE_BYTES) != 0) {
        return 0;
    }
    return 1;
}

static int is_reset_error(int error)
{
    return error == ECONNRESET || error == EPIPE || error == ECONNABORTED;
}

static void *worker_main(void *argument)
{
    WorkerArgument *worker = argument;
    int fd = worker->fd;
    const ClientConfig *config = g_active_config;
    uint64_t deadline_ns = g_run_start_mono_ns + config->duration_seconds * 1000000000ULL;

    for (;;) {
        uint64_t now = gate_now_ns();
        if (now >= deadline_ns) {
            break;
        }

        uint32_t seq = (uint32_t)atomic_fetch_add_explicit(&g_next_seq, 1,
                                                           memory_order_relaxed) + 1u;
        GateRequest request;
        gate_make_request(config->seed, seq, config->ratio_basis_points, &request);
        uint8_t request_payload[GATE_REQUEST_PAYLOAD_BYTES];
        if (gate_encode_request_payload(&request, request_payload) != 0) {
            break;
        }

        RequestRecord record;
        memset(&record, 0, sizeof(record));
        record.seq = seq;
        record.connection_id = (uint32_t)worker->connection_id;
        record.operation = request.op;
        record.start_wall_ns = wall_now_ns();
        record.start_mono_ns = gate_now_ns();

        if (gate_send_frame(fd, GATE_MSG_REQUEST, seq, request_payload,
                            GATE_REQUEST_PAYLOAD_BYTES) != 0) {
            record.end_mono_ns = gate_now_ns();
            record.error_code = -100;
            record.verify_ok = 0;
            write_record(&record);
            atomic_fetch_add(&g_interrupt_count, 1);
            if (is_reset_error(errno)) {
                atomic_fetch_add(&g_reset_count, 1);
            }
            break;
        }

        GateHeader header;
        uint8_t response_payload[GATE_RESPONSE_PAYLOAD_BYTES];
        size_t response_length = 0;
        int frame_result = gate_recv_frame(fd, &header, response_payload,
                                           sizeof(response_payload), &response_length,
                                            GATE_MSG_RESPONSE);
        record.end_mono_ns = gate_now_ns();

        if (frame_result != GATE_FRAME_OK) {
            record.error_code = frame_result;
            record.verify_ok = 0;
            write_record(&record);
            atomic_fetch_add(&g_interrupt_count, 1);
            if (errno == ECONNRESET || errno == EPIPE || frame_result == GATE_FRAME_EOF) {
                if (frame_result == GATE_FRAME_ERROR && is_reset_error(errno)) {
                    atomic_fetch_add(&g_reset_count, 1);
                }
            }
            break;
        }

        GateResponse response;
        if (gate_decode_response_payload(response_payload, response_length, &response) != 0) {
            record.error_code = -101;
            write_record(&record);
            atomic_fetch_add(&g_interrupt_count, 1);
            break;
        }

        record.server_lock_wait_us = response.lock_wait_us;
        record.server_work_us = response.work_us;
        record.response_status = response.status;
        record.verify_ok = verify_response(&request, &header, &response);
        record.error_code = record.verify_ok ? 0 : -102;
        write_record(&record);

        atomic_fetch_add(&g_total_requests, 1);
        if (request.op == GATE_OP_QUERY) {
            atomic_fetch_add(&g_query_requests, 1);
        } else {
            atomic_fetch_add(&g_schedule_requests, 1);
        }
        if (record.verify_ok) {
            atomic_fetch_add(&g_verified_responses, 1);
        } else {
            atomic_fetch_add(&g_mismatch_count, 1);
        }
    }
    return NULL;
}

static int connect_to_server(const ClientConfig *config, int connection_id)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) {
        fprintf(stderr, "socket failed for connection %d: %s\n",
                connection_id, strerror(errno));
        return -1;
    }
    int tcp_no_delay = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &tcp_no_delay, sizeof(tcp_no_delay));
    int keepalive = 1;
    setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &keepalive, sizeof(keepalive));

    struct sockaddr_in address;
    memset(&address, 0, sizeof(address));
    address.sin_family = AF_INET;
    address.sin_port = htons(config->port);
    if (inet_pton(AF_INET, config->host, &address.sin_addr) != 1) {
        fprintf(stderr, "invalid host: %s\n", config->host);
        close(fd);
        return -1;
    }
    if (connect(fd, (struct sockaddr *)&address, sizeof(address)) != 0) {
        fprintf(stderr, "connect failed for connection %d to %s:%u: %s\n",
                connection_id, config->host, config->port, strerror(errno));
        close(fd);
        return -1;
    }
    return fd;
}

static void print_usage(FILE *output, const char *program)
{
    fprintf(output,
            "Usage: %s [options]\n"
            "  --host ADDRESS          Server address (default 127.0.0.1)\n"
            "  --port PORT             Server TCP port (default %u)\n"
            "  --connections COUNT     Persistent connections/worker threads (default 32)\n"
            "  --duration SECONDS      Total run duration (default 120)\n"
            "  --seed INTEGER          Deterministic stream seed (default 20261209)\n"
            "  --long-ratio FLOAT      Schedule fraction, e.g. 0.05 (default 0.05)\n"
            "  --long-ratio-bp COUNT   Schedule fraction in basis points (overrides ratio)\n"
            "  --csv PATH              Per-request CSV output path\n"
            "  --summary PATH           JSON counters output path\n"
            "  --label TEXT            Scenario label\n"
            "  -h, --help              Show this help\n",
            program, GATE_DEFAULT_PORT);
}

static int parse_u64(const char *text, uint64_t *value)
{
    if (text == NULL || text[0] == '\0') {
        return -1;
    }
    char *end = NULL;
    unsigned long long parsed = strtoull(text, &end, 10);
    if (*end != '\0') {
        return -1;
    }
    *value = (uint64_t)parsed;
    return 0;
}

static int parse_config(int argc, char **argv, ClientConfig *config)
{
    config->host = "127.0.0.1";
    config->port = GATE_DEFAULT_PORT;
    config->connections = 32;
    config->duration_seconds = 120;
    config->seed = 20261209ULL;
    config->ratio_basis_points = 500;
    config->csv_path = "results.csv";
    config->summary_path = NULL;
    config->label = "default";

    int ratio_bp_set = 0;
    for (int index = 1; index < argc; ++index) {
        const char *argument = argv[index];
        const char *value = NULL;
        if (strcmp(argument, "--host") == 0 || strcmp(argument, "--port") == 0 ||
            strcmp(argument, "--connections") == 0 || strcmp(argument, "--duration") == 0 ||
            strcmp(argument, "--seed") == 0 || strcmp(argument, "--long-ratio") == 0 ||
            strcmp(argument, "--long-ratio-bp") == 0 || strcmp(argument, "--csv") == 0 ||
            strcmp(argument, "--summary") == 0 || strcmp(argument, "--label") == 0) {
            if (index + 1 >= argc) {
                fprintf(stderr, "Missing value for %s\n", argument);
                return -1;
            }
            value = argv[++index];
        } else if (strcmp(argument, "-h") == 0 || strcmp(argument, "--help") == 0) {
            print_usage(stdout, argv[0]);
            return 2;
        } else {
            fprintf(stderr, "Unknown argument: %s\n", argument);
            return -1;
        }

        if (strcmp(argument, "--host") == 0) {
            config->host = value;
        } else if (strcmp(argument, "--csv") == 0) {
            config->csv_path = value;
        } else if (strcmp(argument, "--summary") == 0) {
            config->summary_path = value;
        } else if (strcmp(argument, "--label") == 0) {
            config->label = value;
        } else if (strcmp(argument, "--long-ratio") == 0) {
            char *end = NULL;
            double ratio = strtod(value, &end);
            if (*end != '\0' || ratio < 0.0 || ratio > 1.0 || !isfinite(ratio)) {
                fprintf(stderr, "Invalid long ratio: %s\n", value);
                return -1;
            }
            config->ratio_basis_points = (uint32_t)llround(ratio * 10000.0);
            ratio_bp_set = 1;
        } else if (strcmp(argument, "--long-ratio-bp") == 0) {
            uint64_t parsed = 0;
            if (parse_u64(value, &parsed) != 0 || parsed > 10000) {
                fprintf(stderr, "Invalid ratio basis points: %s\n", value);
                return -1;
            }
            config->ratio_basis_points = (uint32_t)parsed;
            ratio_bp_set = 1;
        } else {
            uint64_t parsed = 0;
            if (parse_u64(value, &parsed) != 0) {
                fprintf(stderr, "Invalid numeric value for %s: %s\n", argument, value);
                return -1;
            }
            if (strcmp(argument, "--port") == 0) {
                if (parsed == 0 || parsed > 65535) {
                    fprintf(stderr, "Port must be 1..65535\n");
                    return -1;
                }
                config->port = (uint16_t)parsed;
            } else if (strcmp(argument, "--connections") == 0) {
                if (parsed < 1 || parsed > 512) {
                    fprintf(stderr, "Connections must be 1..512\n");
                    return -1;
                }
                config->connections = (int)parsed;
            } else if (strcmp(argument, "--duration") == 0) {
                if (parsed < 1 || parsed > 86400) {
                    fprintf(stderr, "Duration must be 1..86400 seconds\n");
                    return -1;
                }
                config->duration_seconds = parsed;
            } else if (strcmp(argument, "--seed") == 0) {
                config->seed = parsed;
            }
        }
    }
    if (!ratio_bp_set) {
        config->ratio_basis_points = 500;
    }
    return 0;
}

static void write_summary(const ClientConfig *config)
{
    if (config->summary_path == NULL) {
        return;
    }
    FILE *output = fopen(config->summary_path, "w");
    if (output == NULL) {
        fprintf(stderr, "Cannot write summary %s: %s\n", config->summary_path, strerror(errno));
        return;
    }
    fprintf(output,
            "{\n"
            "  \"label\": \"%s\",\n"
            "  \"seed\": %llu,\n"
            "  \"host\": \"%s\",\n"
            "  \"port\": %u,\n"
            "  \"connections\": %d,\n"
            "  \"duration_seconds\": %llu,\n"
            "  \"long_ratio_basis_points\": %u,\n"
            "  \"run_start_mono_ns\": %llu,\n"
            "  \"run_end_mono_ns\": %llu,\n"
            "  \"requests_recorded\": %llu,\n"
            "  \"query_requests\": %llu,\n"
            "  \"schedule_requests\": %llu,\n"
            "  \"verified_responses\": %llu,\n"
            "  \"mismatch_count\": %llu,\n"
            "  \"reset_count\": %llu,\n"
            "  \"interrupt_count\": %llu,\n"
            "  \"csv_path\": \"%s\"\n"
            "}\n",
            config->label, (unsigned long long)config->seed, config->host, config->port,
            config->connections, (unsigned long long)config->duration_seconds,
            config->ratio_basis_points,
            (unsigned long long)g_run_start_mono_ns,
            (unsigned long long)gate_now_ns(),
            (unsigned long long)atomic_load(&g_total_requests),
            (unsigned long long)atomic_load(&g_query_requests),
            (unsigned long long)atomic_load(&g_schedule_requests),
            (unsigned long long)atomic_load(&g_verified_responses),
            (unsigned long long)atomic_load(&g_mismatch_count),
            (unsigned long long)atomic_load(&g_reset_count),
            (unsigned long long)atomic_load(&g_interrupt_count),
            config->csv_path);
    fclose(output);
}

int main(int argc, char **argv)
{
    ClientConfig config;
    int parse_result = parse_config(argc, argv, &config);
    if (parse_result == 2) {
        return 0;
    }
    if (parse_result != 0) {
        print_usage(stderr, argv[0]);
        return 2;
    }
    g_active_config = &config;
    signal(SIGPIPE, SIG_IGN);

    g_csv_file = fopen(config.csv_path, "w");
    if (g_csv_file == NULL) {
        fprintf(stderr, "Cannot open CSV %s: %s\n", config.csv_path, strerror(errno));
        return 1;
    }
    fprintf(g_csv_file,
            "seq,connection_id,op,op_name,request_id,start_wall_ns,start_mono_ns,"
            "end_mono_ns,latency_ns,server_lock_wait_us,server_work_us,"
            "response_status,verify_ok,error\n");

    WorkerArgument *workers = calloc((size_t)config.connections, sizeof(*workers));
    pthread_t *threads = calloc((size_t)config.connections, sizeof(*threads));
    if (workers == NULL || threads == NULL) {
        fprintf(stderr, "Out of memory\n");
        return 1;
    }

    for (int index = 0; index < config.connections; ++index) {
        int fd = connect_to_server(&config, index + 1);
        if (fd < 0) {
            return 1;
        }
        workers[index].connection_id = index + 1;
        workers[index].fd = fd;
    }

    g_run_start_wall_ns = wall_now_ns();
    g_run_start_mono_ns = gate_now_ns();

    for (int index = 0; index < config.connections; ++index) {
        if (pthread_create(&threads[index], NULL, worker_main, &workers[index]) != 0) {
            fprintf(stderr, "pthread_create failed: %s\n", strerror(errno));
            return 1;
        }
    }
    for (int index = 0; index < config.connections; ++index) {
        pthread_join(threads[index], NULL);
    }

    uint64_t run_end_mono = gate_now_ns();
    fclose(g_csv_file);
    for (int index = 0; index < config.connections; ++index) {
        close(workers[index].fd);
    }
    free(workers);
    free(threads);

    write_summary(&config);
    uint64_t interrupts = atomic_load(&g_interrupt_count);
    uint64_t resets = atomic_load(&g_reset_count);
    uint64_t mismatches = atomic_load(&g_mismatch_count);
    printf("client label=%s requests=%llu query=%llu schedule=%llu duration_s=%llu "
           "elapsed_ms=%llu reset=%llu interrupt=%llu mismatch=%llu csv=%s\n",
           config.label,
           (unsigned long long)atomic_load(&g_total_requests),
           (unsigned long long)atomic_load(&g_query_requests),
           (unsigned long long)atomic_load(&g_schedule_requests),
           (unsigned long long)config.duration_seconds,
           (unsigned long long)((run_end_mono - g_run_start_mono_ns) / 1000000ULL),
           (unsigned long long)resets,
           (unsigned long long)interrupts,
           (unsigned long long)mismatches,
           config.csv_path);
    return (interrupts != 0 || resets != 0 || mismatches != 0) ? 1 : 0;
}
