#include "gate_protocol.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>

uint64_t gate_now_ns(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000000000ULL + (uint64_t)now.tv_nsec;
}

void gate_put_be16(uint8_t *buffer, uint16_t value)
{
    buffer[0] = (uint8_t)(value >> 8);
    buffer[1] = (uint8_t)value;
}

void gate_put_be32(uint8_t *buffer, uint32_t value)
{
    buffer[0] = (uint8_t)(value >> 24);
    buffer[1] = (uint8_t)(value >> 16);
    buffer[2] = (uint8_t)(value >> 8);
    buffer[3] = (uint8_t)value;
}

void gate_put_be64(uint8_t *buffer, uint64_t value)
{
    for (int index = 0; index < 8; ++index) {
        buffer[index] = (uint8_t)(value >> (56 - index * 8));
    }
}

uint16_t gate_get_be16(const uint8_t *buffer)
{
    return (uint16_t)(((uint16_t)buffer[0] << 8) | buffer[1]);
}

uint32_t gate_get_be32(const uint8_t *buffer)
{
    return ((uint32_t)buffer[0] << 24) |
           ((uint32_t)buffer[1] << 16) |
           ((uint32_t)buffer[2] << 8) |
           (uint32_t)buffer[3];
}

uint64_t gate_get_be64(const uint8_t *buffer)
{
    uint64_t value = 0;
    for (int index = 0; index < 8; ++index) {
        value = (value << 8) | buffer[index];
    }
    return value;
}

uint64_t gate_splitmix64(uint64_t state)
{
    state += 0x9e3779b97f4a7c15ULL;
    uint64_t value = state;
    value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
    value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
    return value ^ (value >> 31);
}

uint32_t gate_splitmix32(uint32_t state)
{
    state += 0x9e3779b9u;
    uint32_t value = state;
    value = (value ^ (value >> 16)) * 0x85ebca6bu;
    value = (value ^ (value >> 13)) * 0xc2b2ae35u;
    return value ^ (value >> 16);
}

int gate_request_is_schedule(uint64_t seed, uint32_t seq, uint32_t ratio_basis_points)
{
    if (ratio_basis_points == 0) {
        return 0;
    }
    if (ratio_basis_points >= 10000u) {
        return 1;
    }
    uint64_t hash = gate_splitmix64(seed ^ ((uint64_t)seq * 0x9e3779b97f4a7c15ULL));
    return (uint32_t)(hash % 10000ULL) < ratio_basis_points;
}

void gate_make_request(uint64_t seed, uint32_t seq, uint32_t ratio_basis_points, GateRequest *request)
{
    memset(request, 0, sizeof(*request));
    request->seq = seq;
    request->op = gate_request_is_schedule(seed, seq, ratio_basis_points)
                      ? GATE_OP_SCHEDULE
                      : GATE_OP_QUERY;
    uint64_t sequence_material = seed ^ ((uint64_t)seq * 0xd1b54a32d192ed03ULL);
    uint64_t first_hash = gate_splitmix64(sequence_material);
    request->route_id = 1u + (uint32_t)(first_hash % 128ULL);
    request->plate_code = (uint32_t)gate_splitmix64(first_hash ^ 0xa0761d6478bd642fULL);
    request->plan_seed = (uint32_t)gate_splitmix64(first_hash ^ sequence_material);
    request->nonce = gate_splitmix64(seed ^ first_hash ^ ((uint64_t)seq << 32));
    snprintf(request->plate, sizeof(request->plate), "PLATE-%07u",
             request->plate_code % 10000000u);
}

uint32_t gate_expected_result_id(const GateRequest *request)
{
    uint32_t material = request->plate_code;
    material ^= request->route_id * 0x9e3779b1u;
    material ^= request->seq * 0x85ebca6bu;
    material ^= (uint32_t)(request->nonce ^ (request->nonce >> 32));
    return gate_splitmix32(material);
}

void gate_expected_result_code(const GateRequest *request, char code[GATE_RESULT_CODE_BYTES])
{
    uint32_t result_id = gate_expected_result_id(request);
    if (request->op == GATE_OP_SCHEDULE) {
        snprintf(code, GATE_RESULT_CODE_BYTES, "S-%08X", result_id);
    } else {
        snprintf(code, GATE_RESULT_CODE_BYTES, "Q-%08X", result_id);
    }
}

const char *gate_operation_name(uint16_t operation)
{
    if (operation == GATE_OP_QUERY) {
        return "query";
    }
    if (operation == GATE_OP_SCHEDULE) {
        return "schedule";
    }
    return "unknown";
}

int gate_encode_request_payload(const GateRequest *request,
                                uint8_t output[GATE_REQUEST_PAYLOAD_BYTES])
{
    if (request == NULL || output == NULL) {
        return -1;
    }
    memset(output, 0, GATE_REQUEST_PAYLOAD_BYTES);
    gate_put_be32(output + 0, request->seq);
    gate_put_be16(output + 4, request->op);
    gate_put_be16(output + 6, request->flags);
    gate_put_be32(output + 8, request->route_id);
    gate_put_be32(output + 12, request->plate_code);
    gate_put_be32(output + 16, request->plan_seed);
    gate_put_be32(output + 20, request->reserved);
    gate_put_be64(output + 24, request->nonce);
    memcpy(output + 32, request->plate, GATE_PLATE_BYTES);
    return 0;
}

int gate_decode_request_payload(const uint8_t *input, size_t length, GateRequest *request)
{
    if (input == NULL || request == NULL || length != GATE_REQUEST_PAYLOAD_BYTES) {
        return -1;
    }
    memset(request, 0, sizeof(*request));
    request->seq = gate_get_be32(input + 0);
    request->op = gate_get_be16(input + 4);
    request->flags = gate_get_be16(input + 6);
    request->route_id = gate_get_be32(input + 8);
    request->plate_code = gate_get_be32(input + 12);
    request->plan_seed = gate_get_be32(input + 16);
    request->reserved = gate_get_be32(input + 20);
    request->nonce = gate_get_be64(input + 24);
    memcpy(request->plate, input + 32, GATE_PLATE_BYTES);
    request->plate[GATE_PLATE_BYTES - 1] = '\0';
    if (request->op != GATE_OP_QUERY && request->op != GATE_OP_SCHEDULE) {
        return -1;
    }
    return 0;
}

int gate_encode_response_payload(const GateResponse *response,
                                 uint8_t output[GATE_RESPONSE_PAYLOAD_BYTES])
{
    if (response == NULL || output == NULL) {
        return -1;
    }
    memset(output, 0, GATE_RESPONSE_PAYLOAD_BYTES);
    gate_put_be32(output + 0, response->seq);
    gate_put_be16(output + 4, response->op);
    gate_put_be16(output + 6, response->status);
    gate_put_be32(output + 8, response->route_id);
    gate_put_be32(output + 12, response->result_id);
    gate_put_be32(output + 16, response->lock_wait_us);
    gate_put_be32(output + 20, response->work_us);
    gate_put_be64(output + 24, response->nonce);
    memcpy(output + 32, response->plate, GATE_PLATE_BYTES);
    memcpy(output + 48, response->result_code, GATE_RESULT_CODE_BYTES);
    return 0;
}

int gate_decode_response_payload(const uint8_t *input, size_t length, GateResponse *response)
{
    if (input == NULL || response == NULL || length != GATE_RESPONSE_PAYLOAD_BYTES) {
        return -1;
    }
    memset(response, 0, sizeof(*response));
    response->seq = gate_get_be32(input + 0);
    response->op = gate_get_be16(input + 4);
    response->status = gate_get_be16(input + 6);
    response->route_id = gate_get_be32(input + 8);
    response->result_id = gate_get_be32(input + 12);
    response->lock_wait_us = gate_get_be32(input + 16);
    response->work_us = gate_get_be32(input + 20);
    response->nonce = gate_get_be64(input + 24);
    memcpy(response->plate, input + 32, GATE_PLATE_BYTES);
    response->plate[GATE_PLATE_BYTES - 1] = '\0';
    memcpy(response->result_code, input + 48, GATE_RESULT_CODE_BYTES);
    response->result_code[GATE_RESULT_CODE_BYTES - 1] = '\0';
    if (response->op != GATE_OP_QUERY && response->op != GATE_OP_SCHEDULE) {
        return -1;
    }
    return 0;
}

ssize_t gate_read_full(int fd, void *buffer, size_t length)
{
    uint8_t *cursor = buffer;
    size_t total = 0;
    while (total < length) {
        ssize_t received = recv(fd, cursor + total, length - total, 0);
        if (received == 0) {
            return (ssize_t)total;
        }
        if (received < 0) {
            if (errno == EINTR) {
                continue;
            }
            return -1;
        }
        total += (size_t)received;
    }
    return (ssize_t)total;
}

ssize_t gate_write_full(int fd, const void *buffer, size_t length)
{
    const uint8_t *cursor = buffer;
    size_t total = 0;
    while (total < length) {
        ssize_t sent = send(fd, cursor + total, length - total, 0);
        if (sent < 0) {
            if (errno == EINTR) {
                continue;
            }
            return -1;
        }
        total += (size_t)sent;
    }
    return (ssize_t)total;
}

int gate_send_frame(int fd, uint16_t message_type, uint32_t request_id,
                    const uint8_t *payload, uint32_t payload_length)
{
    uint8_t frame[GATE_LENGTH_PREFIX_BYTES + GATE_FIXED_HEADER_BYTES + GATE_MAX_PAYLOAD_BYTES];
    if (payload_length > GATE_MAX_PAYLOAD_BYTES) {
        errno = EINVAL;
        return -1;
    }
    uint32_t frame_length = GATE_FIXED_HEADER_BYTES + payload_length;
    memset(frame, 0, sizeof(frame));
    gate_put_be32(frame + 0, frame_length);
    gate_put_be32(frame + 4, GATE_PROTO_MAGIC);
    gate_put_be16(frame + 8, GATE_PROTO_VERSION);
    gate_put_be16(frame + 10, message_type);
    gate_put_be32(frame + 12, request_id);
    gate_put_be32(frame + 16, payload_length);
    gate_put_be32(frame + 20, 0);
    gate_put_be32(frame + 24, 0);
    if (payload_length != 0) {
        memcpy(frame + GATE_LENGTH_PREFIX_BYTES + GATE_FIXED_HEADER_BYTES,
               payload, payload_length);
    }
    size_t total_length = GATE_LENGTH_PREFIX_BYTES + GATE_FIXED_HEADER_BYTES + payload_length;
    if (gate_write_full(fd, frame, total_length) != (ssize_t)total_length) {
        return -1;
    }
    return 0;
}

int gate_recv_frame(int fd, GateHeader *header, uint8_t *payload,
                    size_t payload_capacity, size_t *payload_length,
                    uint16_t expected_message_type)
{
    uint8_t prefix[GATE_LENGTH_PREFIX_BYTES];
    ssize_t prefix_result = gate_read_full(fd, prefix, sizeof(prefix));
    if (prefix_result == 0) {
        return GATE_FRAME_EOF;
    }
    if (prefix_result != (ssize_t)sizeof(prefix)) {
        return GATE_FRAME_ERROR;
    }

    uint32_t frame_length = gate_get_be32(prefix);
    if (frame_length < GATE_FIXED_HEADER_BYTES ||
        frame_length > GATE_FIXED_HEADER_BYTES + GATE_MAX_PAYLOAD_BYTES) {
        return GATE_FRAME_PROTOCOL;
    }

    uint8_t header_bytes[GATE_FIXED_HEADER_BYTES];
    if (gate_read_full(fd, header_bytes, sizeof(header_bytes)) !=
        (ssize_t)sizeof(header_bytes)) {
        return GATE_FRAME_ERROR;
    }

    header->frame_length = frame_length;
    header->magic = gate_get_be32(header_bytes + 0);
    header->version = gate_get_be16(header_bytes + 4);
    header->message_type = gate_get_be16(header_bytes + 6);
    header->request_id = gate_get_be32(header_bytes + 8);
    header->payload_length = gate_get_be32(header_bytes + 12);
    header->flags = gate_get_be32(header_bytes + 16);
    header->reserved = gate_get_be32(header_bytes + 20);

    if (header->magic != GATE_PROTO_MAGIC ||
        header->version != GATE_PROTO_VERSION ||
        header->message_type != expected_message_type ||
        header->payload_length > GATE_MAX_PAYLOAD_BYTES ||
        header->frame_length != GATE_FIXED_HEADER_BYTES + header->payload_length) {
        return GATE_FRAME_PROTOCOL;
    }
    if (header->payload_length > payload_capacity) {
        return GATE_FRAME_PROTOCOL;
    }

    if (header->payload_length != 0) {
        if (gate_read_full(fd, payload, header->payload_length) !=
            (ssize_t)header->payload_length) {
            return GATE_FRAME_ERROR;
        }
    }
    if (payload_length != NULL) {
        *payload_length = header->payload_length;
    }
    return GATE_FRAME_OK;
}
