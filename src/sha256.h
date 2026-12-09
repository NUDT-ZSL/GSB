#ifndef GLACIER_SHA256_H
#define GLACIER_SHA256_H

#include <stddef.h>

/* 计算 buffer 的 SHA-256，hex_out 至少 65 字节（64 个十六进制字符 + NUL）。成功返回 0。 */
int gr_sha256_buffer(const void *data, size_t length, char hex_out[65]);

#endif
