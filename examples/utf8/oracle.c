#include <stdio.h>
#include "input/utf8.h"

int main(void) {
    for (uint32_t i = 0; i < 65536; ++i) {
        unsigned char data[] = {i >> 8, i, i * 37, i * 71};
        uint32_t point;
        int error;
        unsigned char *rest = utf8_decode(data, &point, &error);
        printf("%u %d %td\n", point, error, rest - data);
    }
}
