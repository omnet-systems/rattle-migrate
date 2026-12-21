#ifndef SENSOR_STATS_H
#define SENSOR_STATS_H

#define SENSOR_WINDOW_SIZE 4u
#define SENSOR_MIN_TEMP (-40)
#define SENSOR_MAX_TEMP 85

typedef struct {
    int ring[SENSOR_WINDOW_SIZE];
    unsigned int head;
    unsigned int fill;
    int window_sum;
    int min_valid;
    int max_valid;
    unsigned int accepted;
    unsigned int rejected;
} SensorStats;

void sensor_init(SensorStats *stats);
void sensor_push_valid(SensorStats *stats, int reading);
int sensor_moving_avg(const SensorStats *stats);
int sensor_ingest_one(SensorStats *stats, int reading);
unsigned int sensor_ingest_batch(SensorStats *stats, const int *samples, unsigned int count);

#endif
