#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#include <openssl/err.h>
#include <openssl/evp.h>
#include <openssl/ssl.h>
#include <openssl/x509.h>

#define logf workshop_logf

#define PROTO_MAGIC "ICE1"
#define FRAME_HEADER_LEN 16
#define MAX_BODY 4096
#define MAX_CONN_ID 80
#define MAX_REQ_ID 96
#define LOG_LINE_CAP 8192
#define THREAD_STACK_SIZE (256u * 1024u)

#define ROLE_LONG_OLD 1
#define ROLE_IDLE_REUSE_OLD 2
#define ROLE_NEW_DURING_SWITCH 3
#define ROLE_LONG_NEW 4

#define MSG_HELLO 1
#define MSG_REQUEST 2
#define MSG_RESPONSE 10
#define MSG_ERROR 20

static pthread_mutex_t g_log_mutex = PTHREAD_MUTEX_INITIALIZER;
static FILE *g_connection_log = NULL;
static FILE *g_request_log = NULL;
static FILE *g_control_log = NULL;

static char g_run_id[64] = "run";
static char g_seed[64] = "0";
static char g_log_dir[512] = ".";

static SSL_CTX *g_old_ctx = NULL;
static SSL_CTX *g_new_ctx = NULL;
static SSL_CTX *g_active_ctx = NULL;
static int g_active_generation = 1;
static char g_old_fingerprint[128] = "";
static char g_new_fingerprint[128] = "";

static volatile sig_atomic_t g_stop_requested = 0;
static int g_wake_pipe[2] = {-1, -1};
static unsigned long long g_accept_sequence = 0;

typedef struct {
    int fd;
    SSL *ssl;
    int certificate_generation;
    unsigned long long accept_sequence;
    char peer_ip[64];
    uint16_t peer_port;
    uint64_t accept_ns;

    uint32_t booth_id;
    char connection_id[MAX_CONN_ID + 1];
    uint8_t role_code;
    char role_name[32];
    uint32_t seed;
    int hello_received;
    uint64_t opened_ns;

    char certificate_subject[512];
    char certificate_serial[160];
    char certificate_fingerprint[128];

    uint64_t request_count;
    uint64_t error_count;
    char close_reason[64];
} Connection;

typedef struct {
    uint32_t booth_id;
    char connection_id[MAX_CONN_ID + 1];
    uint16_t connection_id_len;
    char request_id[MAX_REQ_ID + 1];
    uint16_t request_id_len;
    uint8_t message_type;
    uint32_t shape_id;
    uint32_t path_sequence;
    uint32_t cut_feed_um_per_s;
    uint32_t cut_depth_um;
    int32_t path_x_um;
    int32_t path_y_um;
    int32_t path_z_um;
    uint8_t light_r;
    uint8_t light_g;
    uint8_t light_b;
    uint8_t light_brightness_pct;
    uint32_t receipt_code;
    uint64_t checksum;
} Request;

static uint64_t monotonic_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static uint64_t clock_gettime_ns(clockid_t clock_id) {
    struct timespec ts;
    clock_gettime(clock_id, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static void iso_timestamp(char *buffer, size_t capacity) {
    struct timespec ts;
    struct tm local_time;
    clock_gettime(CLOCK_REALTIME, &ts);
    localtime_r(&ts.tv_sec, &local_time);
    strftime(buffer, capacity, "%Y-%m-%dT%H:%M:%S", &local_time);
    size_t used = strlen(buffer);
    snprintf(buffer + used, capacity - used, ".%09ld%+03d:%02d",
             ts.tv_nsec, (int)(local_time.tm_gmtoff / 3600),
             (int)((local_time.tm_gmtoff % 3600) / 60));
}

static uint16_t read_be16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] << 8 | p[1]);
}

static uint32_t read_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static void write_be16(uint8_t *p, uint16_t value) {
    p[0] = (uint8_t)(value >> 8);
    p[1] = (uint8_t)value;
}

static void write_be32(uint8_t *p, uint32_t value) {
    p[0] = (uint8_t)(value >> 24);
    p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8);
    p[3] = (uint8_t)value;
}

static void write_be64(uint8_t *p, uint64_t value) {
    for (int i = 0; i < 8; ++i) {
        p[i] = (uint8_t)(value >> (56 - 8 * i));
    }
}

static void append_hex(const unsigned char *bytes, size_t length, char *output, size_t capacity) {
    static const char digits[] = "0123456789abcdef";
    size_t offset = 0;
    for (size_t i = 0; i < length; ++i) {
        if (offset + 2 >= capacity) {
            break;
        }
        output[offset++] = digits[bytes[i] >> 4];
        output[offset++] = digits[bytes[i] & 0x0f];
    }
    output[offset] = '\0';
}

static int certificate_fingerprint(X509 *certificate, char *output, size_t capacity) {
    unsigned char digest[EVP_MAX_MD_SIZE];
    unsigned int digest_length = 0;
    if (X509_digest(certificate, EVP_sha256(), digest, &digest_length) != 1) {
        return -1;
    }
    append_hex(digest, digest_length, output, capacity);
    return 0;
}

static void certificate_subject(X509 *certificate, char *output, size_t capacity) {
    char *text = X509_NAME_oneline(X509_get_subject_name(certificate), NULL, 0);
    if (text != NULL) {
        snprintf(output, capacity, "%s", text);
        OPENSSL_free(text);
    } else {
        output[0] = '\0';
    }
}

static void certificate_serial(X509 *certificate, char *output, size_t capacity) {
    BIGNUM *serial_bn = ASN1_INTEGER_to_BN(X509_get_serialNumber(certificate), NULL);
    if (serial_bn != NULL) {
        char *text = BN_bn2hex(serial_bn);
        if (text != NULL) {
            snprintf(output, capacity, "%s", text);
            OPENSSL_free(text);
        }
        BN_free(serial_bn);
    }
    if (output[0] == '\0') {
        snprintf(output, capacity, "unknown");
    }
}

static void log_json_line(FILE *log_file, const char *json) {
    if (log_file == NULL) {
        return;
    }
    pthread_mutex_lock(&g_log_mutex);
    fputs(json, log_file);
    fputc('\n', log_file);
    fflush(log_file);
    pthread_mutex_unlock(&g_log_mutex);
}

__attribute__((format(printf, 2, 3)))
static void logf(FILE *log_file, const char *format, ...) {
    char line[LOG_LINE_CAP];
    va_list arguments;
    va_start(arguments, format);
    vsnprintf(line, sizeof(line), format, arguments);
    va_end(arguments);
    log_json_line(log_file, line);
}

static const char *role_name(uint8_t role_code) {
    switch (role_code) {
        case ROLE_LONG_OLD:
            return "long_existing";
        case ROLE_IDLE_REUSE_OLD:
            return "idle_reuse";
        case ROLE_NEW_DURING_SWITCH:
            return "new_during_switch";
        case ROLE_LONG_NEW:
            return "new_after_switch";
        default:
            return "unknown";
    }
}

static uint64_t fnv1a64(const uint8_t *data, size_t length) {
    uint64_t hash = 0xcbf29ce484222325ULL;
    for (size_t i = 0; i < length; ++i) {
        hash ^= data[i];
        hash *= 0x100000001b3ULL;
    }
    return hash;
}

static SSL_CTX *create_server_context(const char *certificate_path, const char *key_path) {
    SSL_CTX *context = SSL_CTX_new(TLS_server_method());
    if (context == NULL) {
        fprintf(stderr, "SSL_CTX_new failed for %s\n", certificate_path);
        ERR_print_errors_fp(stderr);
        return NULL;
    }
    SSL_CTX_set_min_proto_version(context, TLS1_2_VERSION);
    SSL_CTX_set_session_cache_mode(context, SSL_SESS_CACHE_OFF);
    SSL_CTX_set_options(context, SSL_OP_NO_SSLv2 | SSL_OP_NO_SSLv3 | SSL_OP_NO_TLSv1 |
                                      SSL_OP_NO_TLSv1_1);

    if (SSL_CTX_use_certificate_chain_file(context, certificate_path) != 1) {
        fprintf(stderr, "cannot load certificate %s\n", certificate_path);
        ERR_print_errors_fp(stderr);
        SSL_CTX_free(context);
        return NULL;
    }
    if (SSL_CTX_use_PrivateKey_file(context, key_path, SSL_FILETYPE_PEM) != 1) {
        fprintf(stderr, "cannot load private key %s\n", key_path);
        ERR_print_errors_fp(stderr);
        SSL_CTX_free(context);
        return NULL;
    }
    if (SSL_CTX_check_private_key(context) != 1) {
        fprintf(stderr, "certificate/key mismatch for %s\n", certificate_path);
        SSL_CTX_free(context);
        return NULL;
    }
    SSL_CTX_set_verify(context, SSL_VERIFY_NONE, NULL);
    return context;
}

static void log_certificate_material(int generation, const char *label,
                                     const char *certificate_path,
                                     const char *key_path, SSL_CTX *context) {
    X509 *certificate = SSL_CTX_get0_certificate(context);
    char subject[512] = "";
    char serial[160] = "";
    char fingerprint[128] = "";
    if (certificate != NULL) {
        certificate_subject(certificate, subject, sizeof(subject));
        certificate_serial(certificate, serial, sizeof(serial));
        certificate_fingerprint(certificate, fingerprint, sizeof(fingerprint));
    }
    if (generation == 1) {
        snprintf(g_old_fingerprint, sizeof(g_old_fingerprint), "%s", fingerprint);
    } else {
        snprintf(g_new_fingerprint, sizeof(g_new_fingerprint), "%s", fingerprint);
    }
    logf(g_control_log,
         "{\"event\":\"cert_material\",\"run_id\":\"%s\",\"seed\":\"%s\","
         "\"generation\":%d,\"label\":\"%s\",\"certificate_path\":\"%s\","
         "\"key_path\":\"%s\",\"subject\":\"%s\",\"serial\":\"%s\","
         "\"fingerprint_sha256\":\"%s\",\"ts_ns\":%llu}",
         g_run_id, g_seed, generation, label, certificate_path, key_path,
         subject, serial, fingerprint, (unsigned long long)monotonic_ns());
}

static void rotate_to_new_certificate(void) {
    if (g_active_generation == 2) {
        logf(g_control_log,
             "{\"event\":\"cert_rotate_ignored\",\"run_id\":\"%s\",\"reason\":\"already_new\","
             "\"ts_ns\":%llu}",
             g_run_id, (unsigned long long)monotonic_ns());
        return;
    }
    g_active_ctx = g_new_ctx;
    g_active_generation = 2;
    logf(g_control_log,
         "{\"event\":\"cert_rotate\",\"run_id\":\"%s\",\"seed\":\"%s\","
         "\"old_generation\":1,\"new_generation\":2,"
         "\"old_fingerprint_sha256\":\"%s\",\"new_fingerprint_sha256\":\"%s\","
         "\"rotated_at_ns\":%llu}",
         g_run_id, g_seed, g_old_fingerprint, g_new_fingerprint,
         (unsigned long long)monotonic_ns());
}

static void signal_handler(int signal_number) {
    int saved_errno = errno;
    char wake_byte = (signal_number == SIGUSR1) ? 'R' : 'Q';
    if (g_wake_pipe[1] >= 0) {
        ssize_t written = write(g_wake_pipe[1], &wake_byte, 1);
        (void)written;
    }
    errno = saved_errno;
}

static int read_full(SSL *ssl, uint8_t *buffer, size_t length) {
    size_t offset = 0;
    while (offset < length) {
        int read_count = SSL_read(ssl, buffer + offset, (int)(length - offset));
        if (read_count > 0) {
            offset += (size_t)read_count;
            continue;
        }
        int ssl_error = SSL_get_error(ssl, read_count);
        if (ssl_error == SSL_ERROR_WANT_READ || ssl_error == SSL_ERROR_WANT_WRITE) {
            continue;
        }
        return -1;
    }
    return 0;
}

static int write_full(SSL *ssl, const uint8_t *buffer, size_t length) {
    size_t offset = 0;
    while (offset < length) {
        int write_count = SSL_write(ssl, buffer + offset, (int)(length - offset));
        if (write_count > 0) {
            offset += (size_t)write_count;
            continue;
        }
        int ssl_error = SSL_get_error(ssl, write_count);
        if (ssl_error == SSL_ERROR_WANT_READ || ssl_error == SSL_ERROR_WANT_WRITE) {
            continue;
        }
        return -1;
    }
    return 0;
}

static int read_frame(SSL *ssl, uint8_t header[FRAME_HEADER_LEN], uint8_t *body,
                     size_t body_capacity, uint32_t *body_length, uint16_t *message_type) {
    if (read_full(ssl, header, FRAME_HEADER_LEN) != 0) {
        return 0;
    }
    if (memcmp(header, PROTO_MAGIC, 4) != 0 || read_be16(header + 4) != 1) {
        return -1;
    }
    *message_type = read_be16(header + 6);
    *body_length = read_be32(header + 12);
    if (*body_length > MAX_BODY || *body_length > body_capacity) {
        return -1;
    }
    if (*body_length != 0 && read_full(ssl, body, *body_length) != 0) {
        return -1;
    }
    return 1;
}

static int encode_frame_header(uint8_t *header, uint16_t message_type, uint32_t body_length) {
    memcpy(header, PROTO_MAGIC, 4);
    write_be16(header + 4, 1);
    write_be16(header + 6, message_type);
    write_be32(header + 8, 0);
    write_be32(header + 12, body_length);
    return FRAME_HEADER_LEN;
}

static int parse_hello(const uint8_t *body, size_t length, uint32_t *booth_id,
                       char *connection_id, size_t connection_capacity, uint8_t *role_code,
                       uint32_t *seed) {
    if (length < 7) {
        return -1;
    }
    *booth_id = read_be32(body);
    uint16_t token_length = read_be16(body + 4);
    size_t position = 6;
    if (token_length == 0 || token_length > MAX_CONN_ID) {
        return -1;
    }
    if (position + token_length + 5 != length) {
        return -1;
    }
    if ((size_t)token_length + 1 >= connection_capacity) {
        return -1;
    }
    memcpy(connection_id, body + position, token_length);
    connection_id[token_length] = '\0';
    position += token_length;
    *role_code = body[position++];
    *seed = read_be32(body + position);
    if (*role_code < ROLE_LONG_OLD || *role_code > ROLE_LONG_NEW) {
        return -1;
    }
    return 0;
}

static int parse_request(const uint8_t *body, size_t length, Request *request) {
    memset(request, 0, sizeof(*request));
    if (length < 6) {
        return -1;
    }
    request->booth_id = read_be32(body);
    request->connection_id_len = read_be16(body + 4);
    size_t position = 6;
    if (request->connection_id_len == 0 || request->connection_id_len > MAX_CONN_ID) {
        return -1;
    }
    if (position + request->connection_id_len + 2 > length) {
        return -1;
    }
    memcpy(request->connection_id, body + position, request->connection_id_len);
    request->connection_id[request->connection_id_len] = '\0';
    position += request->connection_id_len;
    request->request_id_len = read_be16(body + position);
    position += 2;
    if (request->request_id_len == 0 || request->request_id_len > MAX_REQ_ID) {
        return -1;
    }
    if (position + request->request_id_len + 29 > length) {
        return -1;
    }
    memcpy(request->request_id, body + position, request->request_id_len);
    request->request_id[request->request_id_len] = '\0';
    position += request->request_id_len;

    request->message_type = body[position++];
    request->shape_id = read_be32(body + position);
    position += 4;
    request->path_sequence = read_be32(body + position);
    position += 4;
    request->cut_feed_um_per_s = read_be32(body + position);
    position += 4;
    request->cut_depth_um = read_be32(body + position);
    position += 4;
    request->path_x_um = (int32_t)read_be32(body + position);
    position += 4;
    request->path_y_um = (int32_t)read_be32(body + position);
    position += 4;
    request->path_z_um = (int32_t)read_be32(body + position);
    position += 4;

    if (request->message_type != 1 && request->message_type != 2) {
        return -1;
    }
    return 0;
}

static void derive_receipt(Request *request) {
    uint32_t x32 = (uint32_t)request->path_x_um;
    uint32_t y32 = (uint32_t)request->path_y_um;
    uint32_t z32 = (uint32_t)request->path_z_um;
    request->light_r = (uint8_t)(
        (request->booth_id * 37u + request->shape_id * 13u +
         request->path_sequence * 17u + (request->cut_feed_um_per_s >> 8)) & 0xffu);
    request->light_g = (uint8_t)(
        (request->booth_id * 73u + (request->cut_depth_um >> 8) + (x32 >> 8) +
         (y32 >> 16)) & 0xffu);
    request->light_b = (uint8_t)(
        (request->shape_id * 19u + request->path_sequence * 23u +
         (request->cut_feed_um_per_s >> 10) + (request->cut_depth_um >> 12) +
         (z32 >> 8)) & 0xffu);
    request->light_brightness_pct = (uint8_t)(
        40u + ((request->booth_id + request->cut_feed_um_per_s / 1000u +
                request->cut_depth_um / 1000u + request->path_sequence) % 60u));
    request->receipt_code = 200;
}

static int send_receipt(SSL *ssl, const uint8_t *request_body, uint32_t request_body_length,
                        const Request *request, uint64_t checksum) {
    uint8_t send_buffer[FRAME_HEADER_LEN + MAX_BODY + 32];
    if (request_body_length > MAX_BODY) {
        return -1;
    }
    size_t offset = 0;
    uint8_t *response_body = send_buffer + FRAME_HEADER_LEN;
    memcpy(response_body, request_body, request_body_length);
    offset += request_body_length;

    response_body[offset++] = 0;
    response_body[offset++] = request->light_r;
    response_body[offset++] = request->light_g;
    response_body[offset++] = request->light_b;
    response_body[offset++] = request->light_brightness_pct;
    write_be32(response_body + offset, request->receipt_code);
    offset += 4;
    write_be64(response_body + offset, checksum);
    offset += 8;

    encode_frame_header(send_buffer, MSG_RESPONSE, (uint32_t)offset);
    if (write_full(ssl, send_buffer, FRAME_HEADER_LEN + offset) != 0) {
        return -1;
    }
    return 0;
}

static int send_protocol_error(SSL *ssl, uint16_t status, const char *message) {
    uint8_t body[256];
    size_t message_length = strlen(message);
    if (message_length > 128) {
        message_length = 128;
    }
    write_be16(body, status);
    write_be16(body + 2, (uint16_t)message_length);
    memcpy(body + 4, message, message_length);
    uint32_t body_length = (uint32_t)(4 + message_length);
    uint8_t header[FRAME_HEADER_LEN];
    encode_frame_header(header, MSG_ERROR, body_length);
    if (write_full(ssl, header, sizeof(header)) != 0) {
        return -1;
    }
    return write_full(ssl, body, body_length);
}

static void log_connection_event(const Connection *connection, const char *event,
                                const char *reason) {
    char timestamp[64];
    iso_timestamp(timestamp, sizeof(timestamp));
    if (strcmp(event, "accept") == 0) {
        logf(g_connection_log,
             "{\"ts_ns\":%llu,\"ts_iso\":\"%s\",\"run_id\":\"%s\",\"event\":\"accept\","
             "\"accept_sequence\":%llu,\"peer_ip\":\"%s\",\"peer_port\":%u,\"fd\":%d,"
             "\"certificate_generation\":%d}",
             (unsigned long long)connection->accept_ns, timestamp, g_run_id,
             (unsigned long long)connection->accept_sequence, connection->peer_ip,
             connection->peer_port, connection->fd, connection->certificate_generation);
        return;
    }

    uint64_t event_ns = monotonic_ns();
    if (strcmp(event, "open") == 0) {
        logf(g_connection_log,
             "{\"ts_ns\":%llu,\"ts_iso\":\"%s\",\"run_id\":\"%s\",\"event\":\"open\","
             "\"accept_sequence\":%llu,\"conn_id\":\"%s\",\"booth_id\":%u,"
             "\"role_code\":%u,\"role\":\"%s\",\"seed\":\"%s\","
             "\"certificate_generation\":%d,\"certificate_subject\":\"%s\","
             "\"certificate_serial\":\"%s\",\"certificate_fingerprint_sha256\":\"%s\","
             "\"tls_version\":\"%s\",\"cipher\":\"%s\",\"peer_ip\":\"%s\","
             "\"peer_port\":%u,\"fd\":%d,\"opened_ns\":%llu}",
             (unsigned long long)event_ns, timestamp, g_run_id,
             (unsigned long long)connection->accept_sequence, connection->connection_id,
             connection->booth_id, connection->role_code, connection->role_name, g_seed,
             connection->certificate_generation, connection->certificate_subject,
             connection->certificate_serial, connection->certificate_fingerprint,
             SSL_get_version(connection->ssl), SSL_get_cipher_name(connection->ssl),
             connection->peer_ip, connection->peer_port, connection->fd,
             (unsigned long long)connection->opened_ns);
    } else if (strcmp(event, "close") == 0) {
        uint64_t lifetime_ms = 0;
        if (connection->hello_received && connection->opened_ns != 0) {
            lifetime_ms = (event_ns - connection->opened_ns) / 1000000ULL;
        }
        logf(g_connection_log,
             "{\"ts_ns\":%llu,\"ts_iso\":\"%s\",\"run_id\":\"%s\",\"event\":\"close\","
             "\"accept_sequence\":%llu,\"conn_id\":\"%s\",\"booth_id\":%u,"
             "\"role\":\"%s\",\"certificate_generation\":%d,\"peer_ip\":\"%s\","
             "\"peer_port\":%u,\"fd\":%d,\"close_reason\":\"%s\","
             "\"requests\":%llu,\"errors\":%llu,\"lifetime_ms\":%llu}",
             (unsigned long long)event_ns, timestamp, g_run_id,
             (unsigned long long)connection->accept_sequence,
             connection->connection_id[0] ? connection->connection_id : "",
             connection->booth_id,
             connection->role_name[0] ? connection->role_name : "unknown",
             connection->certificate_generation, connection->peer_ip,
             connection->peer_port, connection->fd, reason ? reason : "unknown",
             (unsigned long long)connection->request_count,
             (unsigned long long)connection->error_count,
             (unsigned long long)lifetime_ms);
    }
}

static void log_request_record(const Connection *connection, const Request *request,
                               uint64_t received_ns, uint64_t processed_ns,
                               uint64_t checksum, const char *status, const char *result) {
    char timestamp[64];
    iso_timestamp(timestamp, sizeof(timestamp));
    uint64_t server_latency_us = (processed_ns - received_ns) / 1000ULL;
    char checksum_hex[20];
    snprintf(checksum_hex, sizeof(checksum_hex), "%016" PRIx64, checksum);
    logf(g_request_log,
         "{\"ts_ns\":%llu,\"ts_iso\":\"%s\",\"run_id\":\"%s\",\"seed\":\"%s\","
         "\"event\":\"request\",\"request_id\":\"%s\",\"conn_id\":\"%s\","
         "\"booth_id\":%u,\"role_code\":%u,\"role\":\"%s\","
         "\"certificate_generation\":%d,\"certificate_fingerprint_sha256\":\"%s\","
         "\"message_type\":%u,\"shape_id\":%u,\"path_sequence\":%u,"
         "\"cut_feed_um_s\":%u,\"cut_depth_um\":%u,\"path_x_um\":%d,"
         "\"path_y_um\":%d,\"path_z_um\":%d,\"light_r\":%u,\"light_g\":%u,"
         "\"light_b\":%u,\"light_brightness_pct\":%u,\"receipt_code\":%u,"
         "\"checksum_u64\":%llu,\"checksum_hex\":\"%s\","
         "\"server_latency_us\":%llu,\"status\":\"%s\",\"result\":\"%s\","
         "\"peer_port\":%u}",
         (unsigned long long)received_ns, timestamp, g_run_id, g_seed,
         request->request_id, connection->connection_id, connection->booth_id,
         connection->role_code, connection->role_name, connection->certificate_generation,
         connection->certificate_fingerprint, request->message_type, request->shape_id,
         request->path_sequence, request->cut_feed_um_per_s, request->cut_depth_um,
         request->path_x_um, request->path_y_um, request->path_z_um,
         request->light_r, request->light_g, request->light_b,
         request->light_brightness_pct, request->receipt_code,
         (unsigned long long)checksum, checksum_hex,
         (unsigned long long)server_latency_us, status, result, connection->peer_port);
}

static void log_attribution_violation(const Connection *connection, const Request *request) {
    char timestamp[64];
    iso_timestamp(timestamp, sizeof(timestamp));
    logf(g_request_log,
         "{\"ts_iso\":\"%s\",\"run_id\":\"%s\",\"event\":\"attribution_violation\","
         "\"request_id\":\"%s\",\"session_conn_id\":\"%s\",\"session_booth_id\":%u,"
         "\"frame_conn_id\":\"%s\",\"frame_booth_id\":%u,"
         "\"session_certificate_generation\":%d,\"frame_message_type\":%u}",
         timestamp, g_run_id, request->request_id, connection->connection_id,
         connection->booth_id, request->connection_id, request->booth_id,
         connection->certificate_generation, request->message_type);
}

static void *connection_worker(void *argument) {
    Connection *connection = (Connection *)argument;
    SSL *ssl = connection->ssl;
    uint8_t header[FRAME_HEADER_LEN];
    uint8_t body[MAX_BODY];
    char close_reason[64] = "client_closed";

    int handshake_result = SSL_accept(ssl);
    if (handshake_result != 1) {
        int ssl_error = SSL_get_error(ssl, handshake_result);
        snprintf(close_reason, sizeof(close_reason), "tls_handshake_error_%d", ssl_error);
        logf(g_connection_log,
             "{\"ts_ns\":%llu,\"run_id\":\"%s\",\"event\":\"tls_error\","
             "\"accept_sequence\":%llu,\"peer_ip\":\"%s\",\"peer_port\":%u,"
             "\"ssl_error\":%d,\"fd\":%d}",
             (unsigned long long)monotonic_ns(), g_run_id,
             (unsigned long long)connection->accept_sequence, connection->peer_ip,
             connection->peer_port, ssl_error, connection->fd);
        goto cleanup;
    }

    X509 *peer_certificate = SSL_get_certificate(ssl);
    if (peer_certificate != NULL) {
        certificate_subject(peer_certificate, connection->certificate_subject,
                            sizeof(connection->certificate_subject));
        certificate_serial(peer_certificate, connection->certificate_serial,
                           sizeof(connection->certificate_serial));
        certificate_fingerprint(peer_certificate, connection->certificate_fingerprint,
                                sizeof(connection->certificate_fingerprint));
    }

    uint32_t body_length = 0;
    uint16_t message_type = 0;
    int frame_result = read_frame(ssl, header, body, sizeof(body), &body_length,
                                  &message_type);
    if (frame_result == 0) {
        snprintf(close_reason, sizeof(close_reason), "eof_before_hello");
        goto cleanup;
    }
    if (frame_result < 0 || message_type != MSG_HELLO) {
        snprintf(close_reason, sizeof(close_reason), "bad_hello_frame");
        send_protocol_error(ssl, 400, "hello required");
        goto cleanup;
    }

    uint32_t hello_booth = 0;
    uint8_t hello_role = 0;
    uint32_t hello_seed = 0;
    char hello_connection[MAX_CONN_ID + 1];
    if (parse_hello(body, body_length, &hello_booth, hello_connection,
                    sizeof(hello_connection), &hello_role, &hello_seed) != 0) {
        snprintf(close_reason, sizeof(close_reason), "invalid_hello");
        send_protocol_error(ssl, 400, "invalid hello");
        goto cleanup;
    }

    connection->booth_id = hello_booth;
    snprintf(connection->connection_id, sizeof(connection->connection_id), "%s",
             hello_connection);
    connection->role_code = hello_role;
    snprintf(connection->role_name, sizeof(connection->role_name), "%s",
             role_name(hello_role));
    connection->seed = hello_seed;
    connection->hello_received = 1;
    connection->opened_ns = monotonic_ns();
    log_connection_event(connection, "open", NULL);

    for (;;) {
        frame_result = read_frame(ssl, header, body, sizeof(body), &body_length,
                                  &message_type);
        if (frame_result == 0) {
            snprintf(close_reason, sizeof(close_reason), "client_eof");
            break;
        }
        if (frame_result < 0) {
            snprintf(close_reason, sizeof(close_reason), "frame_protocol_error");
            break;
        }
        if (message_type != MSG_REQUEST) {
            snprintf(close_reason, sizeof(close_reason), "unexpected_message_%u",
                     message_type);
            connection->error_count++;
            break;
        }

        Request request;
        if (parse_request(body, body_length, &request) != 0) {
            snprintf(close_reason, sizeof(close_reason), "invalid_request");
            connection->error_count++;
            send_protocol_error(ssl, 400, "invalid request");
            break;
        }

        uint64_t received_ns = monotonic_ns();
        if (request.booth_id != connection->booth_id ||
            strcmp(request.connection_id, connection->connection_id) != 0) {
            connection->error_count++;
            log_attribution_violation(connection, &request);
            send_protocol_error(ssl, 409, "connection booth ownership mismatch");
            snprintf(close_reason, sizeof(close_reason), "attribution_violation");
            break;
        }

        uint64_t checksum = fnv1a64(body, body_length);
        derive_receipt(&request);
        uint64_t processed_ns = monotonic_ns();
        log_request_record(connection, &request, received_ns, processed_ns, checksum,
                           "ok", "success");

        if (send_receipt(ssl, body, body_length, &request, checksum) != 0) {
            connection->error_count++;
            snprintf(close_reason, sizeof(close_reason), "response_write_error");
            break;
        }
        connection->request_count++;
    }

cleanup:
    snprintf(connection->close_reason, sizeof(connection->close_reason), "%s", close_reason);
    log_connection_event(connection, "close", connection->close_reason);
    if (ssl != NULL) {
        SSL_shutdown(ssl);
        SSL_free(ssl);
    }
    if (connection->fd >= 0) {
        close(connection->fd);
    }
    free(connection);
    return NULL;
}

static int write_server_meta(int listen_port) {
    char path[640];
    snprintf(path, sizeof(path), "%s/server_meta.json", g_log_dir);
    FILE *meta = fopen(path, "w");
    if (meta == NULL) {
        perror("open server_meta.json");
        return -1;
    }
    fprintf(meta,
            "{\n  \"pid\": %d,\n  \"port\": %d,\n  \"run_id\": \"%s\",\n"
            "  \"start_wall_ns\": %llu,\n  \"start_monotonic_ns\": %llu\n}\n",
            (int)getpid(), listen_port, g_run_id,
            (unsigned long long)clock_gettime_ns(CLOCK_REALTIME),
            (unsigned long long)monotonic_ns());
    fclose(meta);
    return 0;
}

static void usage(const char *program) {
    fprintf(stderr,
            "usage: %s --log-dir DIR --old-cert FILE --old-key FILE "
            "--new-cert FILE --new-key FILE [--port PORT] [--run-id ID] [--seed SEED]\n",
            program);
}

int main(int argc, char **argv) {
    int port = 18443;
    const char *log_dir = ".";
    const char *old_cert = "certs/old.crt";
    const char *old_key = "certs/old.key";
    const char *new_cert = "certs/new.crt";
    const char *new_key = "certs/new.key";

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--port") == 0 && i + 1 < argc) {
            port = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--log-dir") == 0 && i + 1 < argc) {
            log_dir = argv[++i];
        } else if (strcmp(argv[i], "--old-cert") == 0 && i + 1 < argc) {
            old_cert = argv[++i];
        } else if (strcmp(argv[i], "--old-key") == 0 && i + 1 < argc) {
            old_key = argv[++i];
        } else if (strcmp(argv[i], "--new-cert") == 0 && i + 1 < argc) {
            new_cert = argv[++i];
        } else if (strcmp(argv[i], "--new-key") == 0 && i + 1 < argc) {
            new_key = argv[++i];
        } else if (strcmp(argv[i], "--run-id") == 0 && i + 1 < argc) {
            snprintf(g_run_id, sizeof(g_run_id), "%s", argv[++i]);
        } else if (strcmp(argv[i], "--seed") == 0 && i + 1 < argc) {
            snprintf(g_seed, sizeof(g_seed), "%s", argv[++i]);
        } else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            usage(argv[0]);
            return 0;
        } else {
            fprintf(stderr, "unknown or incomplete argument: %s\n", argv[i]);
            usage(argv[0]);
            return 2;
        }
    }

    snprintf(g_log_dir, sizeof(g_log_dir), "%s", log_dir);
    if (mkdir(g_log_dir, 0755) != 0 && errno != EEXIST) {
        perror("mkdir log directory");
        return 1;
    }

    char path[640];
    snprintf(path, sizeof(path), "%s/connections.jsonl", g_log_dir);
    g_connection_log = fopen(path, "w");
    snprintf(path, sizeof(path), "%s/requests.jsonl", g_log_dir);
    g_request_log = fopen(path, "w");
    snprintf(path, sizeof(path), "%s/control.jsonl", g_log_dir);
    g_control_log = fopen(path, "w");
    if (g_connection_log == NULL || g_request_log == NULL || g_control_log == NULL) {
        perror("open log files");
        return 1;
    }

    OPENSSL_init_ssl(OPENSSL_INIT_LOAD_SSL_STRINGS | OPENSSL_INIT_LOAD_CRYPTO_STRINGS, NULL);
    g_old_ctx = create_server_context(old_cert, old_key);
    g_new_ctx = create_server_context(new_cert, new_key);
    if (g_old_ctx == NULL || g_new_ctx == NULL) {
        return 1;
    }
    g_active_ctx = g_old_ctx;
    g_active_generation = 1;
    log_certificate_material(1, "old", old_cert, old_key, g_old_ctx);
    log_certificate_material(2, "new", new_cert, new_key, g_new_ctx);

    int listen_fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (listen_fd < 0) {
        perror("socket");
        return 1;
    }
    int reuse_address = 1;
    setsockopt(listen_fd, SOL_SOCKET, SO_REUSEADDR, &reuse_address, sizeof(reuse_address));

    struct sockaddr_in listen_address;
    memset(&listen_address, 0, sizeof(listen_address));
    listen_address.sin_family = AF_INET;
    listen_address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    listen_address.sin_port = htons((uint16_t)port);
    if (bind(listen_fd, (struct sockaddr *)&listen_address, sizeof(listen_address)) != 0) {
        perror("bind");
        return 1;
    }
    socklen_t address_length = sizeof(listen_address);
    if (getsockname(listen_fd, (struct sockaddr *)&listen_address, &address_length) != 0) {
        perror("getsockname");
        return 1;
    }
    int actual_port = ntohs(listen_address.sin_port);
    if (listen(listen_fd, 4096) != 0) {
        perror("listen");
        return 1;
    }
    if (write_server_meta(actual_port) != 0) {
        return 1;
    }

    if (pipe2(g_wake_pipe, O_NONBLOCK | O_CLOEXEC) != 0) {
        perror("pipe2");
        return 1;
    }
    struct sigaction action;
    memset(&action, 0, sizeof(action));
    action.sa_handler = signal_handler;
    sigemptyset(&action.sa_mask);
    action.sa_flags = 0;
    if (sigaction(SIGTERM, &action, NULL) != 0 || sigaction(SIGINT, &action, NULL) != 0 ||
        sigaction(SIGUSR1, &action, NULL) != 0) {
        perror("sigaction");
        return 1;
    }

    logf(g_control_log,
         "{\"event\":\"server_start\",\"run_id\":\"%s\",\"seed\":\"%s\","
         "\"listen_host\":\"127.0.0.1\",\"listen_port\":%d,\"active_generation\":1,"
         "\"pid\":%d,\"ts_ns\":%llu}",
         g_run_id, g_seed, actual_port, (int)getpid(),
         (unsigned long long)monotonic_ns());
    fprintf(stdout, "READY port=%d pid=%d run_id=%s\n", actual_port, (int)getpid(), g_run_id);
    fflush(stdout);

    struct pollfd poll_descriptors[2];
    poll_descriptors[0].fd = listen_fd;
    poll_descriptors[0].events = POLLIN;
    poll_descriptors[1].fd = g_wake_pipe[0];
    poll_descriptors[1].events = POLLIN;

    while (!g_stop_requested) {
        int poll_result = poll(poll_descriptors, 2, 1000);
        if (poll_result < 0) {
            if (errno == EINTR) {
                continue;
            }
            perror("poll");
            break;
        }

        if ((poll_descriptors[1].revents & POLLIN) != 0) {
            char wake_bytes[16];
            for (;;) {
                ssize_t count = read(g_wake_pipe[0], wake_bytes, sizeof(wake_bytes));
                if (count <= 0) {
                    break;
                }
                for (ssize_t i = 0; i < count; ++i) {
                    if (wake_bytes[i] == 'R') {
                        rotate_to_new_certificate();
                    } else if (wake_bytes[i] == 'Q') {
                        g_stop_requested = 1;
                    }
                }
            }
        }
        if (g_stop_requested) {
            break;
        }

        if ((poll_descriptors[0].revents & POLLIN) == 0) {
            continue;
        }

        struct sockaddr_in peer_address;
        socklen_t peer_length = sizeof(peer_address);
        int client_fd = accept4(listen_fd, (struct sockaddr *)&peer_address, &peer_length,
                                SOCK_CLOEXEC);
        if (client_fd < 0) {
            if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
                perror("accept4");
            }
            continue;
        }

        Connection *connection = calloc(1, sizeof(Connection));
        if (connection == NULL) {
            close(client_fd);
            continue;
        }
        connection->fd = client_fd;
        int tcp_no_delay = 1;
        if (setsockopt(client_fd, IPPROTO_TCP, TCP_NODELAY, &tcp_no_delay,
                       sizeof(tcp_no_delay)) != 0) {
            fprintf(stderr, "setsockopt TCP_NODELAY failed: %s\n", strerror(errno));
        }
        connection->certificate_generation = g_active_generation;
        connection->accept_sequence = ++g_accept_sequence;
        connection->peer_port = ntohs(peer_address.sin_port);
        inet_ntop(AF_INET, &peer_address.sin_addr, connection->peer_ip,
                  sizeof(connection->peer_ip));
        connection->accept_ns = monotonic_ns();
        connection->ssl = SSL_new(g_active_ctx);
        if (connection->ssl == NULL) {
            ERR_print_errors_fp(stderr);
            close(client_fd);
            free(connection);
            continue;
        }
        if (SSL_set_fd(connection->ssl, client_fd) != 1) {
            ERR_print_errors_fp(stderr);
            SSL_free(connection->ssl);
            close(client_fd);
            free(connection);
            continue;
        }
        log_connection_event(connection, "accept", NULL);

        pthread_attr_t thread_attributes;
        pthread_attr_init(&thread_attributes);
        pthread_attr_setstacksize(&thread_attributes, THREAD_STACK_SIZE);
        pthread_t thread_id;
        int thread_result = pthread_create(&thread_id, &thread_attributes,
                                           connection_worker, connection);
        pthread_attr_destroy(&thread_attributes);
        if (thread_result != 0) {
            fprintf(stderr, "pthread_create failed: %s\n", strerror(thread_result));
            SSL_free(connection->ssl);
            close(client_fd);
            free(connection);
        } else {
            pthread_detach(thread_id);
        }
    }

    logf(g_control_log,
         "{\"event\":\"server_stop\",\"run_id\":\"%s\",\"reason\":\"signal\","
         "\"accepted_connections\":%llu,\"ts_ns\":%llu}",
         g_run_id, (unsigned long long)g_accept_sequence,
         (unsigned long long)monotonic_ns());
    fflush(g_control_log);
    close(listen_fd);
    if (g_wake_pipe[0] >= 0) {
        close(g_wake_pipe[0]);
    }
    if (g_wake_pipe[1] >= 0) {
        close(g_wake_pipe[1]);
    }
    fclose(g_connection_log);
    fclose(g_request_log);
    fclose(g_control_log);
    return 0;
}
