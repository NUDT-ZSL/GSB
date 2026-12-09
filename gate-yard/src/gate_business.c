#include "gate_business.h"

#include <string.h>

static volatile uint64_t g_business_sink;

void gate_business_busy_us(uint32_t microseconds, uint32_t seed)
{
    uint64_t deadline = gate_now_ns() + (uint64_t)microseconds * 1000ULL;
    uint64_t state = (uint64_t)seed * 0x9e3779b97f4a7c15ULL ^ 0x123456789abcdef0ULL;
    uint64_t checksum = 0;
    while (gate_now_ns() < deadline) {
        for (uint32_t index = 0; index < 128; ++index) {
            state = gate_splitmix64(state + index + 0x9e3779b97f4a7c15ULL);
            checksum ^= state;
        }
    }
    g_business_sink += checksum;
}

void gate_business_run_query(const GateRequest *request, uint32_t query_work_us)
{
    gate_business_busy_us(query_work_us, request->plan_seed ^ request->seq);
}

void gate_business_run_schedule(const GateRequest *request, uint32_t long_work_ms)
{
    uint64_t deadline = gate_now_ns() + (uint64_t)long_work_ms * 1000000ULL;
    uint64_t state = gate_splitmix64((uint64_t)request->plan_seed ^
                                    ((uint64_t)request->seq << 32) ^
                                    request->nonce);
    uint64_t checksum = 0;
    uint32_t stage = 0;
    while (gate_now_ns() < deadline) {
        for (uint32_t route = 1; route <= 32; ++route) {
            state = gate_splitmix64(state ^ ((uint64_t)route << 40) ^ stage);
            uint64_t candidate = gate_splitmix64(state + request->route_id);
            checksum ^= candidate;
            state += candidate;
        }
        ++stage;
    }
    g_business_sink += checksum;
}

void gate_business_build_response(const GateRequest *request, uint16_t status,
                                 uint32_t lock_wait_us, uint32_t work_us,
                                 GateResponse *response)
{
    memset(response, 0, sizeof(*response));
    response->seq = request->seq;
    response->op = request->op;
    response->status = status;
    response->route_id = request->route_id;
    response->result_id = gate_expected_result_id(request);
    response->lock_wait_us = lock_wait_us;
    response->work_us = work_us;
    response->nonce = request->nonce;
    memcpy(response->plate, request->plate, GATE_PLATE_BYTES);
    gate_expected_result_code(request, response->result_code);
}
