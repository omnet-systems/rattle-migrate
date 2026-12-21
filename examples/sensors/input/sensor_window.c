#include "sensor_stats.h"

static unsigned int next_slot(unsigned int index) {
    if (index + 1u >= SENSOR_WINDOW_SIZE) {
        return 0u;
    }
    return index + 1u;
}

void sensor_init(SensorStats *stats) {
    for (unsigned int i = 0u; i < SENSOR_WINDOW_SIZE; i++) {
        stats->ring[i] = 0;
    }
    stats->head = 0u;
    stats->fill = 0u;
    stats->window_sum = 0;
    stats->min_valid = 0;
    stats->max_valid = 0;
    stats->accepted = 0u;
    stats->rejected = 0u;
}

void sensor_push_valid(SensorStats *stats, int reading) {
    if (stats->fill == SENSOR_WINDOW_SIZE) {
        stats->window_sum -= stats->ring[stats->head];
    } else {
        stats->fill += 1u;
    }
    stats->ring[stats->head] = reading;
    stats->window_sum += reading;
    stats->head = next_slot(stats->head);

    if (stats->accepted == 0u) {
        stats->min_valid = reading;
        stats->max_valid = reading;
    } else {
        if (reading < stats->min_valid) {
            stats->min_valid = reading;
        }
        if (reading > stats->max_valid) {
            stats->max_valid = reading;
        }
    }
    stats->accepted += 1u;
}

int sensor_moving_avg(const SensorStats *stats) {
    if (stats->fill == 0u) {
        return 0;
    }
    return stats->window_sum / (int)stats->fill;
}
