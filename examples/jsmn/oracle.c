// Harness for reviewed, length-prefixed fixtures of at most 255 bytes.
#include <stdio.h>
#include "input/jsmn.h"

int main(void) {
    const int capacities[] = {-1, 0, 1, 2, 4, 16, 128};
    int n;
    while ((n = getchar()) != EOF) {
        char input[256] = {0};
        if (fread(input, 1, n, stdin) != (size_t)n) return 1;
        for (unsigned k = 0; k < sizeof capacities / sizeof *capacities; k++) {
            jsmn_parser parser;
            jsmn_init(&parser);
            jsmntok_t tokens[128] = {0};
            int capacity = capacities[k];
            int result = jsmn_parse(&parser, input, n, capacity < 0 ? NULL : tokens,
                                    capacity < 0 ? 0 : (unsigned)capacity);
            printf("%d %u %u %d", result, parser.pos, parser.toknext, parser.toksuper);
            if (parser.toknext > 128) return 2;
            for (unsigned i = 0; i < parser.toknext; ++i) {
                const jsmntok_t *t = &tokens[i];
                printf(" %d,%d,%d,%d", (int)t->type, t->start, t->end, t->size);
#ifdef JSMN_PARENT_LINKS
                printf(",%d", t->parent);
#endif
            }
            putchar('\n');
        }
    }
    return ferror(stdin);
}
