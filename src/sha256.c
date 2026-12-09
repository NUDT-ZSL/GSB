#include "sha256.h"
#include "glacier_reduce.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t rotr32(uint32_t value, unsigned amount) {
    return (value >> amount) | (value << (32 - amount));
}

static void sha256_compress(uint32_t state[8], const uint8_t block[64]) {
    static const uint32_t k[64] = {
        0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u,
        0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
        0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
        0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
        0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
        0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
        0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
        0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
        0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
        0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
        0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u,
        0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
        0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u,
        0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
        0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
        0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u
    };

    uint32_t w[64];
    for (int i = 0; i < 16; i++) {
        w[i] = ((uint32_t)block[i * 4] << 24) | ((uint32_t)block[i * 4 + 1] << 16) |
               ((uint32_t)block[i * 4 + 2] << 8) | (uint32_t)block[i * 4 + 3];
    }
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = rotr32(w[i - 15], 7) ^ rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = rotr32(w[i - 2], 17) ^ rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }

    uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
    uint32_t e = state[4], f = state[5], g = state[6], h = state[7];
    for (int i = 0; i < 64; i++) {
        uint32_t s1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
        uint32_t ch = (e & f) ^ (~e & g);
        uint32_t temp1 = h + s1 + ch + k[i] + w[i];
        uint32_t s0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t temp2 = s0 + maj;
        h = g; g = f; f = e; e = d + temp1;
        d = c; c = b; b = a; a = temp1 + temp2;
    }
    state[0] += a; state[1] += b; state[2] += c; state[3] += d;
    state[4] += e; state[5] += f; state[6] += g; state[7] += h;
}

int gr_sha256_buffer(const void *data, size_t length, char hex_out[65]) {
    static const char hex[] = "0123456789abcdef";
    uint32_t state[8] = {
        0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
        0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u
    };
    const uint8_t *bytes = (const uint8_t *)data;
    size_t offset = 0;
    uint8_t block[64];

    while (length - offset >= 64) {
        sha256_compress(state, bytes + offset);
        offset += 64;
    }
    size_t remaining = length - offset;
    memcpy(block, bytes + offset, remaining);
    block[remaining++] = 0x80;
    if (remaining > 56) {
        while (remaining < 64) block[remaining++] = 0;
        sha256_compress(state, block);
        remaining = 0;
    }
    while (remaining < 56) block[remaining++] = 0;
    uint64_t bit_length = (uint64_t)length * 8u;
    for (int i = 7; i >= 0; i--) {
        block[remaining++] = (uint8_t)((bit_length >> (i * 8)) & 0xFFu);
    }
    sha256_compress(state, block);

    for (int i = 0; i < 8; i++) {
        for (int byte = 0; byte < 4; byte++) {
            uint8_t value = (uint8_t)((state[i] >> (24 - byte * 8)) & 0xFFu);
            hex_out[(i * 4 + byte) * 2] = hex[value >> 4];
            hex_out[(i * 4 + byte) * 2 + 1] = hex[value & 0x0Fu];
        }
    }
    hex_out[64] = '\0';
    return 0;
}

gr_status gr_sha256_file(const char *path, char hex_out[65]) {
    FILE *file = fopen(path, "rb");
    if (!file) return GR_ERR_IO;
    /* 结果文件很小（逐区段 JSON），一次性读入后计算；不涉及批记录。 */
    if (fseek(file, 0, SEEK_END) != 0) { fclose(file); return GR_ERR_IO; }
    long size_long = ftell(file);
    if (size_long < 0) { fclose(file); return GR_ERR_IO; }
    rewind(file);
    size_t size = (size_t)size_long;
    uint8_t *buffer = (uint8_t *)malloc(size ? size : 1);
    if (!buffer) { fclose(file); return GR_ERR_NOMEM; }
    size_t read_count = fread(buffer, 1, size, file);
    fclose(file);
    gr_sha256_buffer(buffer, read_count, hex_out);
    free(buffer);
    return GR_OK;
}
