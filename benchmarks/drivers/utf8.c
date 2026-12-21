#include <stdint.h>
#include <stdio.h>
#include "utf8/input/utf8.h"

int main(void) {
    uint64_t sum = 0;
    uint32_t state = 3767;
    for (uint32_t i = 0; i < 30000000; ++i) {
        state = state * 1664525u + 1013904223u;
        unsigned char data[4] = {state, state >> 8, state >> 16, state >> 24};
        uint32_t point;
        int error;
        unsigned char *next = utf8_decode(data, &point, &error);
        sum += point + (uint32_t)error + (uint32_t)(next - data);
    }
    printf("%llu\n", (unsigned long long)sum);
}
