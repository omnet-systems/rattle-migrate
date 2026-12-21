#include <stdint.h>
#include <stdio.h>
#include "inih/input/ini.c"

static char *read_line(char *dest, int capacity, void *context) {
    unsigned char *bytes = context;
    unsigned int pos = bytes[0];
    if (!bytes[pos]) return NULL;
    int n = 0;
    while (n < capacity-1 && bytes[pos]) {
        unsigned char ch = bytes[pos++];
        dest[n++] = (char)ch;
        if (ch == '\n') break;
    }
    dest[n] = 0;
    bytes[0] = (unsigned char)pos;
    return dest;
}

static int handle(void *user, const char *section, const char *key, const char *value) {
    unsigned char *sum = user;
    *sum = (unsigned char)(*sum + section[0] + key[0] + value[0]);
    return 1;
}

int main(void) {
    unsigned char bytes[] = " [app]\ncount=0\nmode = blue ; comment\n[device]\nport: 45\nname = tests\n";
    uint64_t sum = 0;
    for (int i = 0; i < 500000; i++) {
        bytes[0] = 1;
        bytes[13] = '0' + i%10;
        unsigned char s = 0;
        if (ini_parse_stream(read_line, bytes, handle, &s)) return 1;
        sum += s;
    }
    printf("%llu\n", (unsigned long long)sum);
}
