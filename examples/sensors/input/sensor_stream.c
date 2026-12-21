#include "sensor_stats.h"

static int is_in_range(int reading) {
    return (reading >= SENSOR_MIN_TEMP) && (reading <= SENSOR_MAX_TEMP);
}

int sensor_ingest_one(SensorStats *stats, int reading) {
    if (!is_in_range(reading)) {
        stats->rejected += 1u;
        return 0;
    }
    sensor_push_valid(stats, reading);
    return 1;
}

unsigned int sensor_ingest_batch(SensorStats *stats, const int *samples, unsigned int count) {
    if (count == 0u) {
        return 0u;
    }
    unsigned int batch_accepted = 0u;
    for (unsigned int i = 0u; i < count; i++) {
        if (sensor_ingest_one(stats, samples[i])) {
            batch_accepted += 1u;
        }
    }
    return batch_accepted;
}
