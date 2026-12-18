/* Independent driver: reads inputs.txt, calls goertzel() from the exported generated C, prints %.17g outputs.
   With "bench K R" it times R repetitions of K calls on case 47 and prints ns per call per repetition. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
#include "goertzel.h"
#ifdef _WIN32
#include <windows.h>
static double now_ns(void) { LARGE_INTEGER f, c; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&c); return (double)c.QuadPart * 1e9 / (double)f.QuadPart; }
#else
static double now_ns(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e9 + t.tv_nsec; }
#endif
static double rd(FILE *f) { char b[64]; if (fscanf(f, "%63s", b) != 1) exit(2); return strtod(b, NULL); }
int main(int argc, char **argv) {
    FILE *f = fopen(argv[1], "r"); int n; char expect[16]; double fr[12], fs, x[102], y[12], bfr[12], bfs = 0, bx[102];
    if (!f || fscanf(f, "%d", &n) != 1) return 2;
    int bench = argc > 2 && !strcmp(argv[2], "bench");
    for (int c = 0; c < n; c++) {
        int id; if (fscanf(f, "%d %15s", &id, expect) != 2) return 2;
        for (int i = 0; i < 12; i++) fr[i] = rd(f);
        fs = rd(f);
        for (int i = 0; i < 102; i++) x[i] = rd(f);
        if (bench) { if (id == 47) { memcpy(bfr, fr, sizeof fr); bfs = fs; memcpy(bx, x, sizeof x); } continue; }
        goertzel(fr, fs, x, y);
        printf("%d", id); for (int i = 0; i < 12; i++) printf(" %.17g", y[i]); printf("\n");
    }
    if (bench) {
        long k = atol(argv[3]); int reps = atoi(argv[4]); volatile double sink = 0;
        for (int w = 0; w < 1000; w++) { goertzel(bfr, bfs, bx, y); sink += y[0]; }
        for (int r = 0; r < reps; r++) {
            double t0 = now_ns();
            for (long j = 0; j < k; j++) { bx[0] += 0.0 * sink; goertzel(bfr, bfs, bx, y); sink += y[j % 12]; }
            printf("%.3f\n", (now_ns() - t0) / (double)k);
        }
    }
    return 0;
}
