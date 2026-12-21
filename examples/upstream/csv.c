#include <stdio.h>
#include <string.h>
#include "libcsv.c"

int main(void) {
    unsigned char data[64], out[132];
    while (fread(data, 1, sizeof data, stdin) == sizeof data) {
        size_t n = data[63] % 64;
        size_t cap = data[62] % 132;
        memset(out, 0x5a, sizeof out);
        size_t required = csv_write(NULL, 0, data, n);
        size_t empty = csv_write(out, cap, NULL, n);
        size_t used = data[61] & 1 ? csv_write(out, cap, data, n)
                                   : csv_write2(out, cap, data, n, data[60]);
        printf("%zu %zu %zu ", required, empty, used);
        for (size_t j = 0; j < sizeof out; j++) printf("%02x", (unsigned)out[j]);
        putchar('\n');
    }
    return ferror(stdin) != 0;
}
