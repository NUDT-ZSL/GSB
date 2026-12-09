#include "gate_business.h"
#include "gate_protocol.h"
#include "gate_runtime.h"

#include <arpa/inet.h>
#include <dirent.h>
#include <errno.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <semaphore.h>
#include <signal.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define GATE_QUERY_SHARD_COUNT 16u
#define GATE_WORKER_MAX 256

typedef struct {
    const char *host;
    uint16_t port;
    int worker_count;
    uint32_t query_work_us;
    uint32_t long_work_ms;
    uint32_t long_concurrency;
    const char *control_socket_path;
    const char *log_path;
    uint32_t slow_log_ms;
} ServerConfig;

typedef struct {
    atomic_uint_fast64_t requests_total;
    atomic_uint_fast64_t responses_sent;
    atomic_uint_fast64_t query_total;
    atomic_uint_fast64_t schedule_total;
    atomic_uint_fast64_t protocol_errors;
    atomic_uint_fast64_t query_lock_wait_sum_us;
    atomic_uint_fast64_t query_lock_wait_max_us;
    atomic_uint_fast64_t schedule_lock_wait_sum_us;
    atomic_uint_fast64_t schedule_lock_wait_max_us;
} ServerMetrics;

typedef struct ConnectionNode {
    int fd;
    struct ConnectionNode *next;
} ConnectionNode;

typedef struct {
    pthread_mutex_t lock;
    pthread_cond_t condition;
    ConnectionNode *head;
    ConnectionNode *tail;
    int stopped;
    uint64_t pushed;
    uint64_t popped;
} ConnectionQueue;

static volatile sig_atomic_t g_stop_requested = 0;
static FILE *g_log_file = NULL;
static pthread_mutex_t g_log_lock = PTHREAD_MUTEX_INITIALIZER;
static ServerConfig g_config;
static ServerMetrics g_metrics;
static ConnectionQueue g_connection_queue;
static int g_control_listen_fd = -1;

static atomic_int g_runtime_mode = GATE_RUNTIME_LEGACY;
static atomic_uint_fast64_t g_repair_generation = 0;
static atomic_uint_fast64_t g_repair_applied_ns = 0;

static pthread_mutex_t g_legacy_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t g_query_shard_locks[GATE_QUERY_SHARD_COUNT];
static sem_t g_long_slot_semaphore;

int apply_online_fix(void)
{
    atomic_store_explicit(&g_runtime_mode, GATE_RUNTIME_FIXED, memory_order_release);
    atomic_fetch_add_explicit(&g_repair_generation, 1, memory_order_acq_rel);
    atomic_store_explicit(&g_repair_applied_ns, gate_now_ns(), memory_order_release);
    return 0;
}

int gate_runtime_current_mode(void)
{
    return atomic_load_explicit(&g_runtime_mode, memory_order_acquire);
}

const char *gate_runtime_mode_name(int mode)
{
    return mode == GATE_RUNTIME_FIXED ? "fixed-split-locks" : "legacy-global-lock";
}

uint64_t gate_runtime_repair_generation(void)
{
    return atomic_load_explicit(&g_repair_generation, memory_order_acquire);
}

uint64_t gate_runtime_repair_applied_ns(void)
{
    return atomic_load_explicit(&g_repair_applied_ns, memory_order_acquire);
}

static long current_tid(void)
{
    return (long)syscall(SYS_gettid);
}

static void log_event(const char *event, const char *format, ...)
{
    struct timespec real_time;
    struct tm calendar_time;
    char timestamp[40];

    clock_gettime(CLOCK_REALTIME, &real_time);
    localtime_r(&real_time.tv_sec, &calendar_time);
    strftime(timestamp, sizeof(timestamp), "%Y-%m-%dT%H:%M:%S%z", &calendar_time);

    pthread_mutex_lock(&g_log_lock);
    FILE *output = g_log_file != NULL ? g_log_file : stderr;
    fprintf(output, "%s.%03ld tid=%ld event=%s",
            timestamp, (long)(real_time.tv_nsec / 1000000L), current_tid(), event);
    if (format != NULL) {
        va_list arguments;
        va_start(arguments, format);
        fputc(' ', output);
        vfprintf(output, format, arguments);
        va_end(arguments);
    }
    fputc('\n', output);
    fflush(output);
    pthread_mutex_unlock(&g_log_lock);
}

static void handle_termination_signal(int signal_number)
{
    (void)signal_number;
    g_stop_requested = 1;
}

static int count_open_file_descriptors(void)
{
    DIR *directory = opendir("/proc/self/fd");
    if (directory == NULL) {
        return -1;
    }
    int count = 0;
    struct dirent *entry;
    while ((entry = readdir(directory)) != NULL) {
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        ++count;
    }
    closedir(directory);
    return count;
}

static int count_threads(void)
{
    FILE *status = fopen("/proc/self/status", "r");
    if (status == NULL) {
        return -1;
    }
    char line[256];
    int thread_count = -1;
    while (fgets(line, sizeof(line), status) != NULL) {
        if (strncmp(line, "Threads:", 8) == 0) {
            thread_count = atoi(line + 8);
            break;
        }
    }
    fclose(status);
    return thread_count;
}

static void update_wait_max(atomic_uint_fast64_t *sum, atomic_uint_fast64_t *maximum,
                            uint32_t value)
{
    atomic_fetch_add_explicit(sum, value, memory_order_relaxed);
    uint64_t previous = atomic_load_explicit(maximum, memory_order_relaxed);
    while ((uint64_t)value > previous) {
        if (atomic_compare_exchange_weak_explicit(maximum, &previous, (uint64_t)value,
                                                   memory_order_relaxed,
                                                   memory_order_relaxed)) {
            break;
        }
    }
}

static void log_runtime_stats(void)
{
    log_event("runtime_stats",
              "mode=%s requests=%llu responses=%llu query=%llu schedule=%llu "
              "protocol_errors=%llu query_wait_sum_us=%llu query_wait_max_us=%llu "
              "schedule_wait_sum_us=%llu schedule_wait_max_us=%llu threads=%d fds=%d",
              gate_runtime_mode_name(gate_runtime_current_mode()),
              (unsigned long long)atomic_load(&g_metrics.requests_total),
              (unsigned long long)atomic_load(&g_metrics.responses_sent),
              (unsigned long long)atomic_load(&g_metrics.query_total),
              (unsigned long long)atomic_load(&g_metrics.schedule_total),
              (unsigned long long)atomic_load(&g_metrics.protocol_errors),
              (unsigned long long)atomic_load(&g_metrics.query_lock_wait_sum_us),
              (unsigned long long)atomic_load(&g_metrics.query_lock_wait_max_us),
              (unsigned long long)atomic_load(&g_metrics.schedule_lock_wait_sum_us),
              (unsigned long long)atomic_load(&g_metrics.schedule_lock_wait_max_us),
              count_threads(), count_open_file_descriptors());
}

static void *monitor_main(void *argument)
{
    (void)argument;
    while (!g_stop_requested) {
        for (int tick = 0; tick < 50 && !g_stop_requested; ++tick) {
            struct timespec delay = {0, 100000000L};
            nanosleep(&delay, NULL);
        }
        if (!g_stop_requested) {
            log_runtime_stats();
        }
    }
    return NULL;
}

static void queue_init(ConnectionQueue *queue)
{
    memset(queue, 0, sizeof(*queue));
    pthread_mutex_init(&queue->lock, NULL);
    pthread_cond_init(&queue->condition, NULL);
}

static int queue_push(ConnectionQueue *queue, int fd)
{
    ConnectionNode *node = calloc(1, sizeof(*node));
    if (node == NULL) {
        return -1;
    }
    node->fd = fd;
    pthread_mutex_lock(&queue->lock);
    if (queue->stopped) {
        pthread_mutex_unlock(&queue->lock);
        free(node);
        return -1;
    }
    if (queue->tail == NULL) {
        queue->head = node;
        queue->tail = node;
    } else {
        queue->tail->next = node;
        queue->tail = node;
    }
    ++queue->pushed;
    pthread_cond_signal(&queue->condition);
    pthread_mutex_unlock(&queue->lock);
    return 0;
}

static int queue_pop(ConnectionQueue *queue, int *fd)
{
    pthread_mutex_lock(&queue->lock);
    while (queue->head == NULL && !queue->stopped) {
        pthread_cond_wait(&queue->condition, &queue->lock);
    }
    if (queue->head == NULL) {
        pthread_mutex_unlock(&queue->lock);
        return -1;
    }
    ConnectionNode *node = queue->head;
    queue->head = node->next;
    if (queue->head == NULL) {
        queue->tail = NULL;
    }
    *fd = node->fd;
    free(node);
    ++queue->popped;
    pthread_mutex_unlock(&queue->lock);
    return 0;
}

static void queue_shutdown(ConnectionQueue *queue)
{
    pthread_mutex_lock(&queue->lock);
    queue->stopped = 1;
    pthread_cond_broadcast(&queue->condition);
    pthread_mutex_unlock(&queue->lock);
}

static void process_one_request(int fd, const GateRequest *request, const ServerConfig *config)
{
    GateResponse response;
    uint8_t response_payload[GATE_RESPONSE_PAYLOAD_BYTES];
    uint32_t lock_wait_us = 0;
    uint32_t work_us = 0;
    int mode = gate_runtime_current_mode();

    if (mode == GATE_RUNTIME_LEGACY) {
        uint64_t lock_start = gate_now_ns();
        pthread_mutex_lock(&g_legacy_lock);
        uint64_t lock_acquired = gate_now_ns();
        lock_wait_us = (uint32_t)((lock_acquired - lock_start) / 1000ULL);

        uint64_t work_start = gate_now_ns();
        if (request->op == GATE_OP_QUERY) {
            gate_business_run_query(request, config->query_work_us);
        } else {
            gate_business_run_schedule(request, config->long_work_ms);
        }
        uint64_t work_end = gate_now_ns();
        work_us = (uint32_t)((work_end - work_start) / 1000ULL);
        pthread_mutex_unlock(&g_legacy_lock);
    } else if (request->op == GATE_OP_QUERY) {
        unsigned shard = (unsigned)(request->route_id % GATE_QUERY_SHARD_COUNT);
        uint64_t lock_start = gate_now_ns();
        pthread_mutex_lock(&g_query_shard_locks[shard]);
        uint64_t lock_acquired = gate_now_ns();
        lock_wait_us = (uint32_t)((lock_acquired - lock_start) / 1000ULL);

        uint64_t work_start = gate_now_ns();
        gate_business_run_query(request, config->query_work_us);
        uint64_t work_end = gate_now_ns();
        work_us = (uint32_t)((work_end - work_start) / 1000ULL);
        pthread_mutex_unlock(&g_query_shard_locks[shard]);
    } else {
        uint64_t wait_start = gate_now_ns();
        while (sem_wait(&g_long_slot_semaphore) != 0 && errno == EINTR) {
        }
        uint64_t slot_acquired = gate_now_ns();
        lock_wait_us = (uint32_t)((slot_acquired - wait_start) / 1000ULL);

        uint64_t work_start = gate_now_ns();
        gate_business_run_schedule(request, config->long_work_ms);
        uint64_t work_end = gate_now_ns();
        work_us = (uint32_t)((work_end - work_start) / 1000ULL);
        sem_post(&g_long_slot_semaphore);
    }

    gate_business_build_response(request, GATE_STATUS_OK, lock_wait_us, work_us, &response);
    if (gate_encode_response_payload(&response, response_payload) != 0) {
        log_event("response_encode_failed", "seq=%u", request->seq);
        return;
    }

    atomic_fetch_add_explicit(&g_metrics.requests_total, 1, memory_order_relaxed);
    if (request->op == GATE_OP_QUERY) {
        atomic_fetch_add_explicit(&g_metrics.query_total, 1, memory_order_relaxed);
        update_wait_max(&g_metrics.query_lock_wait_sum_us,
                        &g_metrics.query_lock_wait_max_us, lock_wait_us);
    } else {
        atomic_fetch_add_explicit(&g_metrics.schedule_total, 1, memory_order_relaxed);
        update_wait_max(&g_metrics.schedule_lock_wait_sum_us,
                        &g_metrics.schedule_lock_wait_max_us, lock_wait_us);
    }

    if (gate_send_frame(fd, GATE_MSG_RESPONSE, request->seq,
                        response_payload, GATE_RESPONSE_PAYLOAD_BYTES) != 0) {
        atomic_fetch_add_explicit(&g_metrics.protocol_errors, 1, memory_order_relaxed);
        log_event("response_send_failed", "seq=%u fd=%d error=%s",
                  request->seq, fd, strerror(errno));
        return;
    }
    atomic_fetch_add_explicit(&g_metrics.responses_sent, 1, memory_order_relaxed);

    uint64_t slow_threshold_us = (uint64_t)config->slow_log_ms * 1000ULL;
    if ((uint64_t)lock_wait_us + (uint64_t)work_us >= slow_threshold_us) {
        log_event("slow_request",
                  "seq=%u op=%s route=%u mode=%s lock_wait_us=%u work_us=%u",
                  request->seq, gate_operation_name(request->op), request->route_id,
                  gate_runtime_mode_name(mode), lock_wait_us, work_us);
    }
}

static void serve_connection(int fd, const ServerConfig *config)
{
    uint8_t payload[GATE_MAX_PAYLOAD_BYTES];
    for (;;) {
        GateHeader header;
        size_t payload_length = 0;
        int frame_result = gate_recv_frame(fd, &header, payload, sizeof(payload),
                                           &payload_length, GATE_MSG_REQUEST);
        if (frame_result == GATE_FRAME_EOF) {
            log_event("peer_closed", "fd=%d", fd);
            return;
        }
        if (frame_result != GATE_FRAME_OK) {
            atomic_fetch_add_explicit(&g_metrics.protocol_errors, 1, memory_order_relaxed);
            log_event("frame_error", "fd=%d result=%d error=%s",
                      fd, frame_result, strerror(errno));
            return;
        }

        GateRequest request;
        if (gate_decode_request_payload(payload, payload_length, &request) != 0) {
            atomic_fetch_add_explicit(&g_metrics.protocol_errors, 1, memory_order_relaxed);
            log_event("bad_request", "fd=%d payload_bytes=%zu", fd, payload_length);
            return;
        }
        process_one_request(fd, &request, config);
    }
}

static void *worker_main(void *argument)
{
    (void)argument;
    for (;;) {
        int fd = -1;
        if (queue_pop(&g_connection_queue, &fd) != 0) {
            return NULL;
        }
        log_event("connection_worker_assigned", "fd=%d", fd);
        serve_connection(fd, &g_config);
        close(fd);
        log_event("connection_worker_released", "fd=%d", fd);
    }
}

static void control_write_text(int fd, const char *text)
{
    (void)gate_write_full(fd, text, strlen(text));
}

static void handle_control_command(int client_fd, char *command)
{
    char *token = strtok(command, " \r\n");
    if (token == NULL) {
        control_write_text(client_fd, "ERROR empty_command\n");
        return;
    }

    if (strcmp(token, "PING") == 0) {
        char reply[256];
        snprintf(reply, sizeof(reply),
                 "PONG ok pid=%ld mode=%s generation=%llu\n",
                 (long)getpid(), gate_runtime_mode_name(gate_runtime_current_mode()),
                 (unsigned long long)gate_runtime_repair_generation());
        control_write_text(client_fd, reply);
    } else if (strcmp(token, "STATUS") == 0) {
        char reply[1024];
        snprintf(reply, sizeof(reply),
                 "STATUS ok pid=%ld mode=%s generation=%llu repaired_ns=%llu "
                 "requests=%llu query=%llu schedule=%llu responses=%llu "
                 "query_wait_max_us=%llu schedule_wait_max_us=%llu threads=%d fds=%d\n",
                 (long)getpid(), gate_runtime_mode_name(gate_runtime_current_mode()),
                 (unsigned long long)gate_runtime_repair_generation(),
                 (unsigned long long)gate_runtime_repair_applied_ns(),
                 (unsigned long long)atomic_load(&g_metrics.requests_total),
                 (unsigned long long)atomic_load(&g_metrics.query_total),
                 (unsigned long long)atomic_load(&g_metrics.schedule_total),
                 (unsigned long long)atomic_load(&g_metrics.responses_sent),
                 (unsigned long long)atomic_load(&g_metrics.query_lock_wait_max_us),
                 (unsigned long long)atomic_load(&g_metrics.schedule_lock_wait_max_us),
                 count_threads(), count_open_file_descriptors());
        control_write_text(client_fd, reply);
    } else if (strcmp(token, "REPAIR") == 0) {
        apply_online_fix();
        log_event("online_repair_applied",
                  "interface=control_socket generation=%llu mode=%s repaired_ns=%llu",
                  (unsigned long long)gate_runtime_repair_generation(),
                  gate_runtime_mode_name(gate_runtime_current_mode()),
                  (unsigned long long)gate_runtime_repair_applied_ns());
        char reply[256];
        snprintf(reply, sizeof(reply),
                 "REPAIR_OK mode=%s generation=%llu repaired_ns=%llu\n",
                 gate_runtime_mode_name(gate_runtime_current_mode()),
                 (unsigned long long)gate_runtime_repair_generation(),
                 (unsigned long long)gate_runtime_repair_applied_ns());
        control_write_text(client_fd, reply);
    } else {
        control_write_text(client_fd, "ERROR unknown_command\n");
    }
}

static void *control_main(void *argument)
{
    const ServerConfig *config = argument;
    int listen_fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (listen_fd < 0) {
        log_event("control_socket_failed", "error=%s", strerror(errno));
        return NULL;
    }

    struct sockaddr_un address;
    memset(&address, 0, sizeof(address));
    address.sun_family = AF_UNIX;
    if (strlen(config->control_socket_path) >= sizeof(address.sun_path)) {
        log_event("control_socket_failed", "reason=path_too_long path=%s",
                  config->control_socket_path);
        close(listen_fd);
        return NULL;
    }
    snprintf(address.sun_path, sizeof(address.sun_path), "%s", config->control_socket_path);
    unlink(config->control_socket_path);
    if (bind(listen_fd, (struct sockaddr *)&address, sizeof(address)) != 0) {
        log_event("control_bind_failed", "path=%s error=%s",
                  config->control_socket_path, strerror(errno));
        close(listen_fd);
        return NULL;
    }
    if (chmod(config->control_socket_path, 0600) != 0) {
        log_event("control_chmod_failed", "error=%s", strerror(errno));
    }
    if (listen(listen_fd, 16) != 0) {
        log_event("control_listen_failed", "error=%s", strerror(errno));
        close(listen_fd);
        unlink(config->control_socket_path);
        return NULL;
    }
    g_control_listen_fd = listen_fd;
    log_event("control_socket_ready", "path=%s", config->control_socket_path);

    while (!g_stop_requested) {
        int client_fd = accept(listen_fd, NULL, NULL);
        if (client_fd < 0) {
            if (errno == EINTR) {
                continue;
            }
            if (g_stop_requested) {
                break;
            }
            log_event("control_accept_failed", "error=%s", strerror(errno));
            continue;
        }
        char command[512];
        ssize_t received = recv(client_fd, command, sizeof(command) - 1, 0);
        if (received > 0) {
            command[received] = '\0';
            handle_control_command(client_fd, command);
        }
        close(client_fd);
    }
    close(listen_fd);
    unlink(config->control_socket_path);
    g_control_listen_fd = -1;
    return NULL;
}

static void print_usage(FILE *output, const char *program)
{
    fprintf(output,
            "Usage: %s [options]\n"
            "  --host ADDRESS          Bind address (default 127.0.0.1)\n"
            "  --port PORT             Business TCP port (default %u)\n"
            "  --workers COUNT         Fixed connection worker count (default 64)\n"
            "  --query-us MICROSECONDS Regular query work (default 120)\n"
            "  --long-ms MILLISECONDS  Long schedule work (default 100)\n"
            "  --long-concurrency N    Fixed-path long slot count (default 1)\n"
            "  --control-socket PATH   Unix control socket path\n"
            "  --log-file PATH         Structured log path (default logs/gate-server.log; - for stderr)\n"
            "  --slow-log-ms MS        Slow request threshold (default 100)\n"
            "  -h, --help              Show this help\n",
            program, GATE_DEFAULT_PORT);
}

static int parse_uint32(const char *text, uint32_t *value)
{
    if (text == NULL || text[0] == '\0') {
        return -1;
    }
    char *end = NULL;
    unsigned long parsed = strtoul(text, &end, 10);
    if (*end != '\0' || parsed > UINT32_MAX) {
        return -1;
    }
    *value = (uint32_t)parsed;
    return 0;
}

static int parse_config(int argc, char **argv, ServerConfig *config)
{
    config->host = "127.0.0.1";
    config->port = GATE_DEFAULT_PORT;
    config->worker_count = 64;
    config->query_work_us = 120;
    config->long_work_ms = 100;
    config->long_concurrency = 1;
    config->control_socket_path = "run/gate-control.sock";
    config->log_path = "logs/gate-server.log";
    config->slow_log_ms = 100;

    for (int index = 1; index < argc; ++index) {
        const char *argument = argv[index];
        const char *value = NULL;
        if (strcmp(argument, "--host") == 0 || strcmp(argument, "--port") == 0 ||
            strcmp(argument, "--workers") == 0 || strcmp(argument, "--query-us") == 0 ||
            strcmp(argument, "--long-ms") == 0 || strcmp(argument, "--long-concurrency") == 0 ||
            strcmp(argument, "--control-socket") == 0 || strcmp(argument, "--log-file") == 0 ||
            strcmp(argument, "--slow-log-ms") == 0) {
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
        } else if (strcmp(argument, "--control-socket") == 0) {
            config->control_socket_path = value;
        } else if (strcmp(argument, "--log-file") == 0) {
            config->log_path = value;
        } else {
            uint32_t parsed = 0;
            if (parse_uint32(value, &parsed) != 0) {
                fprintf(stderr, "Invalid numeric value for %s: %s\n", argument, value);
                return -1;
            }
            if (strcmp(argument, "--port") == 0) {
                if (parsed == 0 || parsed > 65535) {
                    fprintf(stderr, "Port must be in 1..65535\n");
                    return -1;
                }
                config->port = (uint16_t)parsed;
            } else if (strcmp(argument, "--workers") == 0) {
                if (parsed < 1 || parsed > GATE_WORKER_MAX) {
                    fprintf(stderr, "Workers must be in 1..%d\n", GATE_WORKER_MAX);
                    return -1;
                }
                config->worker_count = (int)parsed;
            } else if (strcmp(argument, "--query-us") == 0) {
                config->query_work_us = parsed;
            } else if (strcmp(argument, "--long-ms") == 0) {
                if (parsed == 0 || parsed > 600000) {
                    fprintf(stderr, "Long work must be in 1..600000 ms\n");
                    return -1;
                }
                config->long_work_ms = parsed;
            } else if (strcmp(argument, "--long-concurrency") == 0) {
                if (parsed < 1 || parsed > 64) {
                    fprintf(stderr, "Long concurrency must be in 1..64\n");
                    return -1;
                }
                config->long_concurrency = parsed;
            } else if (strcmp(argument, "--slow-log-ms") == 0) {
                if (parsed == 0 || parsed > 600000) {
                    fprintf(stderr, "Slow log threshold must be in 1..600000 ms\n");
                    return -1;
                }
                config->slow_log_ms = parsed;
            }
        }
    }
    return 0;
}

int main(int argc, char **argv)
{
    ServerConfig config;
    int parse_result = parse_config(argc, argv, &config);
    if (parse_result == 2) {
        return 0;
    }
    if (parse_result != 0) {
        print_usage(stderr, argv[0]);
        return 2;
    }
    g_config = config;

    if (strcmp(config.log_path, "-") != 0) {
        g_log_file = fopen(config.log_path, "a");
        if (g_log_file == NULL) {
            fprintf(stderr, "Cannot open log file %s: %s\n", config.log_path, strerror(errno));
        }
    }

    struct sigaction terminate_action;
    memset(&terminate_action, 0, sizeof(terminate_action));
    terminate_action.sa_handler = handle_termination_signal;
    sigemptyset(&terminate_action.sa_mask);
    sigaction(SIGTERM, &terminate_action, NULL);
    sigaction(SIGINT, &terminate_action, NULL);
    signal(SIGPIPE, SIG_IGN);

    for (unsigned shard = 0; shard < GATE_QUERY_SHARD_COUNT; ++shard) {
        pthread_mutex_init(&g_query_shard_locks[shard], NULL);
    }
    if (sem_init(&g_long_slot_semaphore, 0, config.long_concurrency) != 0) {
        log_event("semaphore_init_failed", "error=%s", strerror(errno));
        return 1;
    }
    queue_init(&g_connection_queue);

    int listen_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (listen_fd < 0) {
        log_event("listen_socket_failed", "error=%s", strerror(errno));
        return 1;
    }
    int reuse_address = 1;
    setsockopt(listen_fd, SOL_SOCKET, SO_REUSEADDR, &reuse_address, sizeof(reuse_address));

    struct sockaddr_in listen_address;
    memset(&listen_address, 0, sizeof(listen_address));
    listen_address.sin_family = AF_INET;
    listen_address.sin_port = htons(config.port);
    if (inet_pton(AF_INET, config.host, &listen_address.sin_addr) != 1) {
        log_event("invalid_bind_host", "host=%s", config.host);
        close(listen_fd);
        return 2;
    }
    if (bind(listen_fd, (struct sockaddr *)&listen_address, sizeof(listen_address)) != 0) {
        log_event("bind_failed", "host=%s port=%u error=%s",
                  config.host, config.port, strerror(errno));
        close(listen_fd);
        return 1;
    }
    if (listen(listen_fd, 1024) != 0) {
        log_event("listen_failed", "port=%u error=%s", config.port, strerror(errno));
        close(listen_fd);
        return 1;
    }

    pthread_t worker_threads[GATE_WORKER_MAX];
    for (int worker = 0; worker < config.worker_count; ++worker) {
        if (pthread_create(&worker_threads[worker], NULL, worker_main, NULL) != 0) {
            log_event("worker_create_failed", "worker=%d error=%s", worker, strerror(errno));
            return 1;
        }
    }

    pthread_t monitor_thread;
    if (pthread_create(&monitor_thread, NULL, monitor_main, NULL) != 0) {
        log_event("monitor_create_failed", "error=%s", strerror(errno));
        return 1;
    }
    pthread_detach(monitor_thread);

    pthread_t control_thread;
    if (pthread_create(&control_thread, NULL, control_main, &g_config) != 0) {
        log_event("control_create_failed", "error=%s", strerror(errno));
        return 1;
    }
    pthread_detach(control_thread);

    log_event("server_ready",
              "pid=%ld host=%s port=%u workers=%d query_work_us=%u long_work_ms=%u "
              "long_concurrency=%u mode=%s control_socket=%s",
              (long)getpid(), config.host, config.port, config.worker_count,
              config.query_work_us, config.long_work_ms, config.long_concurrency,
              gate_runtime_mode_name(gate_runtime_current_mode()),
              config.control_socket_path);

    while (!g_stop_requested) {
        struct sockaddr_in peer_address;
        socklen_t peer_length = sizeof(peer_address);
        int client_fd = accept(listen_fd, (struct sockaddr *)&peer_address, &peer_length);
        if (client_fd < 0) {
            if (errno == EINTR) {
                continue;
            }
            if (g_stop_requested) {
                break;
            }
            log_event("accept_failed", "error=%s", strerror(errno));
            continue;
        }

        int tcp_no_delay = 1;
        setsockopt(client_fd, IPPROTO_TCP, TCP_NODELAY,
                   &tcp_no_delay, sizeof(tcp_no_delay));
        int keepalive = 1;
        setsockopt(client_fd, SOL_SOCKET, SO_KEEPALIVE, &keepalive, sizeof(keepalive));
        char peer_text[INET_ADDRSTRLEN] = {0};
        inet_ntop(AF_INET, &peer_address.sin_addr, peer_text, sizeof(peer_text));
        log_event("tcp_accepted", "fd=%d peer=%s port=%u",
                  client_fd, peer_text, ntohs(peer_address.sin_port));
        if (queue_push(&g_connection_queue, client_fd) != 0) {
            close(client_fd);
        }
    }

    log_event("server_stopping", "reason=signal");
    close(listen_fd);
    queue_shutdown(&g_connection_queue);
    for (int worker = 0; worker < config.worker_count; ++worker) {
        pthread_join(worker_threads[worker], NULL);
    }
    if (g_control_listen_fd >= 0) {
        close(g_control_listen_fd);
    }
    remove(config.control_socket_path);
    log_runtime_stats();
    log_event("server_stopped", NULL);
    if (g_log_file != NULL) {
        fclose(g_log_file);
    }
    return 0;
}
