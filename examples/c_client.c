/* 外部进程调用示例: 动态链接 libspdsolve.so, 高频调用 C ABI。
 * 构建: make build/c_client
 * 运行: LD_LIBRARY_PATH=build build/c_client [calls]
 */
#define _POSIX_C_SOURCE 199309L
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "kernel.h"

int main(int argc, char** argv) {
  long calls = argc > 1 ? atol(argv[1]) : 100000;
  /* 一个 4x4 对称正定矩阵(行主序) */
  const double a[16] = {4.0, 1.0, 0.5, 0.25,
                        1.0, 3.0, 0.75, 0.5,
                        0.5, 0.75, 2.5, 1.0,
                        0.25, 0.5, 1.0, 2.0};
  double ainv[16];
  unsigned flags = 0;
  struct timespec t0, t1;
  clock_gettime(CLOCK_MONOTONIC, &t0);
  for (long i = 0; i < calls; ++i) flags += spd_inverse(4, a, ainv);
  clock_gettime(CLOCK_MONOTONIC, &t1);
  double sec = (double)(t1.tv_sec - t0.tv_sec) + 1e-9 * (double)(t1.tv_nsec - t0.tv_nsec);
  printf("calls=%ld wall=%.3fs throughput=%.0f calls/s last_flags=%u\n",
         calls, sec, calls / sec, flags);
  printf("ainv[0..3] = %.6f %.6f %.6f %.6f\n", ainv[0], ainv[1], ainv[2], ainv[3]);
  return 0;
}
