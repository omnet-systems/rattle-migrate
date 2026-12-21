#include <stdio.h>
#include "cJSON.c"

int main(void) {
    unsigned char data[65] = {0};
    cJSON_Minify(NULL);
    while (fread(data, 1, 64, stdin) == 64) {
        unsigned value = parse_hex4(data);
        double x = data[0];
        int close = compare_double(x, x + data[1] * DBL_EPSILON);
        unsigned char other[65] = {0};
        for (size_t i = 0; i < 64; i++) other[i] = (unsigned char)toupper(data[i]);
        int folded = case_insensitive_strcmp(data, other);
        int offset = case_insensitive_strcmp(data, data + 1);
        int same = case_insensitive_strcmp(data, data);
        int missing = case_insensitive_strcmp(NULL, data);
        cJSON_Minify((char *)data);
        printf("%u %d %d %d %d %d ", value, close, folded, offset, same, missing);
        for (size_t j = 0; j < sizeof data; j++) printf("%02x", (unsigned)data[j]);
        putchar('\n');
    }
    return ferror(stdin) != 0;
}
