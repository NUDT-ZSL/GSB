#ifndef GATE_BUSINESS_H
#define GATE_BUSINESS_H

#include "gate_protocol.h"

void gate_business_busy_us(uint32_t microseconds, uint32_t seed);
void gate_business_run_query(const GateRequest *request, uint32_t query_work_us);
void gate_business_run_schedule(const GateRequest *request, uint32_t long_work_ms);
void gate_business_build_response(const GateRequest *request, uint16_t status,
                                 uint32_t lock_wait_us, uint32_t work_us,
                                 GateResponse *response);

#endif
