// Exercise inih's callback entry point on length-framed byte strings.
#include "input/ini.h"
#include <stdio.h>
#include <string.h>

typedef struct {
    unsigned char data[65536];
    int pos;
    int size;
} Stream;

static char *read_line(char *dest, int capacity, void *context) {
    Stream *in = context;
    if (in->pos == in->size) return NULL;
    int n = 0;
    while (n < capacity - 1 && in->pos < in->size) {
        unsigned char ch = in->data[in->pos++];
        dest[n++] = (char)ch;
        if (ch == '\n') break;
    }
    dest[n] = 0;
    return dest;
}

static void field(const char *s) {
    putchar(' ');
    for (; *s; ++s) printf("%02x", (unsigned int)(unsigned char)*s);
}

static int handle(void *user, const char *section, const char *key, const char *value
#if INI_HANDLER_LINENO
                  , int lineno
#endif
) {
    unsigned char *count = user;
    ++*count;
    putchar('|');
    field(section);
    field(key);
    field(value);
#if INI_HANDLER_LINENO
    printf(" %d", lineno);
#endif
    return strcmp(key, "fail") != 0;
}

int main(void) {
    Stream data;
    for (;;) {
        int lo = getchar();
        if (lo == EOF) return 0;
        int hi = getchar();
        if (hi == EOF) return 2;
        data.size = lo + 256 * hi;
        data.pos = 0;
        if (fread(data.data, 1, data.size, stdin) != (size_t)data.size) return 3;
        unsigned char calls = 0;
        int result = ini_parse_stream(read_line, &data, handle, &calls);
        printf("#%d,%d,%u\n", result, data.pos, (unsigned int)calls);
    }
}
