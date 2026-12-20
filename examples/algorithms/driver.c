#include <stdio.h>
#include "leetcode/src/69.c"
#include "leetcode/src/1137.c"
#include "leetcode/src/201.c"
#include "leetcode/src/509.c"

int main(void) {
    for (int i = 0; i < 4096; ++i) {
        printf("%d %d %d %d\n", mySqrt(i * 997), tribonacci(i % 38),
               rangeBitwiseAnd(i, i + i % 127), fib(i % 20));
    }
}
