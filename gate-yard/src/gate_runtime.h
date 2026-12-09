#ifndef GATE_RUNTIME_H
#define GATE_RUNTIME_H

#include <stdint.h>

enum gate_runtime_mode {
    GATE_RUNTIME_LEGACY = 0,
    GATE_RUNTIME_FIXED = 1
};

int apply_online_fix(void);
int gate_runtime_current_mode(void);
const char *gate_runtime_mode_name(int mode);
uint64_t gate_runtime_repair_generation(void);
uint64_t gate_runtime_repair_applied_ns(void);

#endif
