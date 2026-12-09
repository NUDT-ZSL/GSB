#ifndef GATE_PROTOCOL_H
#define GATE_PROTOCOL_H

#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#define GATE_DEFAULT_PORT 18080
#define GATE_DEFAULT_CONTROL_PORT 18090
#define GATE_PROTO_MAGIC 0x47415431u
#define GATE_PROTO_VERSION 1u
#define GATE_LENGTH_PREFIX_BYTES 4u
#define GATE_FIXED_HEADER_BYTES 24u
#define GATE_MAX_PAYLOAD_BYTES 512u
#define GATE_REQUEST_PAYLOAD_BYTES 48u
#define GATE_RESPONSE_PAYLOAD_BYTES 64u
#define GATE_PLATE_BYTES 16u
#define GATE_RESULT_CODE_BYTES 16u

enum gate_message_type {
    GATE_MSG_REQUEST = 1,
    GATE_MSG_RESPONSE = 2
};

enum gate_operation {
    GATE_OP_QUERY = 1,
    GATE_OP_SCHEDULE = 2
};

enum gate_status {
    GATE_STATUS_OK = 0,
    GATE_STATUS_BAD_FRAME = 1,
    GATE_STATUS_BAD_REQUEST = 2,
    GATE_STATUS_INTERNAL = 3
};

enum gate_frame_result {
    GATE_FRAME_OK = 0,
    GATE_FRAME_EOF = 1,
    GATE_FRAME_ERROR = -1,
    GATE_FRAME_PROTOCOL = -2
};

typedef struct {
    uint32_t seq;
    uint16_t op;
    uint16_t flags;
    uint32_t route_id;
    uint32_t plate_code;
    uint32_t plan_seed;
    uint32_t reserved;
    uint64_t nonce;
    char plate[GATE_PLATE_BYTES];
} GateRequest;

typedef struct {
    uint32_t seq;
    uint16_t op;
    uint16_t status;
    uint32_t route_id;
    uint32_t result_id;
    uint32_t lock_wait_us;
    uint32_t work_us;
    uint64_t nonce;
    char plate[GATE_PLATE_BYTES];
    char result_code[GATE_RESULT_CODE_BYTES];
} GateResponse;

typedef struct {
    uint32_t frame_length;
    uint32_t magic;
    uint16_t version;
    uint16_t message_type;
    uint32_t request_id;
    uint32_t payload_length;
    uint32_t flags;
    uint32_t reserved;
} GateHeader;

uint64_t gate_now_ns(void);
void gate_put_be16(uint8_t *buffer, uint16_t value);
void gate_put_be32(uint8_t *buffer, uint32_t value);
void gate_put_be64(uint8_t *buffer, uint64_t value);
uint16_t gate_get_be16(const uint8_t *buffer);
uint32_t gate_get_be32(const uint8_t *buffer);
uint64_t gate_get_be64(const uint8_t *buffer);
uint64_t gate_splitmix64(uint64_t state);
uint32_t gate_splitmix32(uint32_t state);
int gate_request_is_schedule(uint64_t seed, uint32_t seq, uint32_t ratio_basis_points);
void gate_make_request(uint64_t seed, uint32_t seq, uint32_t ratio_basis_points, GateRequest *request);
uint32_t gate_expected_result_id(const GateRequest *request);
void gate_expected_result_code(const GateRequest *request, char code[GATE_RESULT_CODE_BYTES]);
const char *gate_operation_name(uint16_t operation);
int gate_encode_request_payload(const GateRequest *request, uint8_t output[GATE_REQUEST_PAYLOAD_BYTES]);
int gate_decode_request_payload(const uint8_t *input, size_t length, GateRequest *request);
int gate_encode_response_payload(const GateResponse *response, uint8_t output[GATE_RESPONSE_PAYLOAD_BYTES]);
int gate_decode_response_payload(const uint8_t *input, size_t length, GateResponse *response);
ssize_t gate_read_full(int fd, void *buffer, size_t length);
ssize_t gate_write_full(int fd, const void *buffer, size_t length);
int gate_send_frame(int fd, uint16_t message_type, uint32_t request_id,
                    const uint8_t *payload, uint32_t payload_length);
int gate_recv_frame(int fd, GateHeader *header, uint8_t *payload,
                    size_t payload_capacity, size_t *payload_length,
                    uint16_t expected_message_type);
#endif
