// Contract tests for the exact integer geometry / attribution core.
// The detailed known-answer cases live in gsb::runSelfTest() so the same
// checks run through the shipped CLI (`gsb-channel selftest`) as well.
#include "channel.hpp"

int main() {
    return gsb::runSelfTest();
}
