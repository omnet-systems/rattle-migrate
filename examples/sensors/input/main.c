#include <stdio.h>
#include "sensor_stats.h"

int main(void) {
    SensorStats stats;
    const int batch1[4] = {20, 24, 150, 28};
    const int batch2[5] = {32, -55, 36, 40, -8};

    sensor_init(&stats);
    unsigned int n0 = sensor_ingest_batch(&stats, batch1, 0u);
    printf("init: added=%u fill=%u avg=%d\n", n0, stats.fill, sensor_moving_avg(&stats));

    unsigned int n1 = sensor_ingest_batch(&stats, batch1, 4u);
    printf("batch1: added=%u acc=%u rej=%u fill=%u avg=%d min=%d max=%d\n",
           n1, stats.accepted, stats.rejected, stats.fill,
           sensor_moving_avg(&stats), stats.min_valid, stats.max_valid);

    unsigned int n2 = sensor_ingest_batch(&stats, batch2, 5u);
    printf("batch2: added=%u acc=%u rej=%u fill=%u head=%u avg=%d min=%d max=%d\n",
           n2, stats.accepted, stats.rejected, stats.fill, stats.head,
           sensor_moving_avg(&stats), stats.min_valid, stats.max_valid);

    return 0;
}
