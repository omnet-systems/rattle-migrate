#include <stdint.h>
#include <stdio.h>
#include "jsmn/input/jsmn.h"

int main(void) {
    char json[] = "{\"t\":0,\"city\":\"Basel\",\"log\":[true,false,7],\"ok\":null}";
    uint64_t sum = 0;
    jsmntok_t tokens[32] = {0};
    for (int i = 0; i < 1500000; ++i) {
        json[5] = '0' + i % 10;
        jsmn_parser parser;
        jsmn_init(&parser);
        int n = jsmn_parse(&parser, json, sizeof(json)-1, tokens, 32);
        if (n < 0) return 1;
        sum += n + parser.pos;
        for (int j = 0; j < n; ++j) {
            sum += tokens[j].start + tokens[j].end + tokens[j].size + tokens[j].type;
        }
    }
    printf("%llu\n", (unsigned long long)sum);
}
