#include <stdio.h>
#include "utf8.h"

int main(void) {
    char text[68] = {0};
    while (fread(text, 1, 64, stdin) == 64) {
        unsigned char *raw = (unsigned char *)text;
        size_t n = raw[63] % 65;
        int cp = (raw[60] + 256 * raw[61] + 65536 * raw[62]) % 0x110000;
        if (cp >= 0xd800 && cp <= 0xdfff) cp = 0xfffd;
        char bytes[5] = {0};
        char *next = utf8catcodepoint(bytes, cp, raw[59] % 5);
        char *bad = utf8valid(text), *partial = utf8nvalid(text, n);
        printf("%zu %zu %zu %zu %d %d %td %td ",
               utf8len(text), utf8nlen(text, n), utf8size(text), utf8nsize_lazy(text, n),
               utf8cmp(text, text + 1), utf8ncmp(text, text + 1, n),
               bad ? bad - text : -1, partial ? partial - text : -1);
        printf("%d %d %d %d %zu %zu %td ", utf8lwrcodepoint(cp), utf8uprcodepoint(cp),
               utf8islower(cp), utf8isupper(cp), utf8codepointsize(cp),
               utf8codepointcalcsize(text), next ? next - bytes : -1);
        for (size_t j = 0; j < sizeof bytes; j++) printf("%02x", (unsigned char)bytes[j]);
        putchar('\n');
    }
    return ferror(stdin) != 0;
}
