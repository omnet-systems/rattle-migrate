#include <stdint.h>
#include <stdio.h>
// One translation unit gives both optimizers visibility of the complete loop.
#include "sensors/input/sensor_window.c"
#include "sensors/input/sensor_stream.c"

int main(void) {
    SensorStats stats;
    sensor_init(&stats);
    uint64_t sum = 0;
    uint32_t state = 3767;
    for (uint32_t i = 0; i < 20000000; ++i) {
        state = state * 1664525u + 1013904223u;
        int sample = (int)(state >> 24) - 100;
        sensor_ingest_one(&stats, sample);
        sum += 100 + sensor_moving_avg(&stats);
    }
    printf("%llu %u %u\n", (unsigned long long)sum, stats.accepted, stats.rejected);
}
