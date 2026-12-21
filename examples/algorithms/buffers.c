/* Reviewed routines included verbatim from the pinned source inventory. */
#include "host.inc"
#include "leetcode/src/5.c"
#include "leetcode/src/17.c"
#include "leetcode/src/37.c"
#include "leetcode/src/66.c"
#include "leetcode/src/901.c"
#include "leetcode/src/1089.c"

static void buffers(void) {
    for (int number = 0; number < 1000; ++number) {
        int width = number < 10 ? 1 : number < 100 ? 2 : 3;
        int storage[] = {number / 100, number / 10 % 10, number % 10};
        int *digits = storage + 3 - width;
        int size;
        int *out = plusOne(digits, width, &size);
        printf("digits %d ", out != digits);
        for (int j = 0; j < size; ++j) printf("%d", out[j]);
        putchar('\n');
        if (out != digits) free(out);
    }

    /* The source allocates sizeof(char *) bytes, including the terminator. */
    for (int size = 1; size <= 7; ++size) {
        for (int mask = 0; mask < (1 << size); ++mask) {
            char text[8] = {0};
            for (int i = 0; i < size; ++i) text[i] = 'a' + ((mask >> i) & 1);
            char *out = longestPalindrome(text);
            printf("text %d %s\n", out != text, out);
            if (out != text) free(out);
        }
    }

    for (int mask = 0; mask < 128; ++mask) {
        int data[7];
        for (int i = 0; i < 7; ++i) data[i] = (mask >> i) & 1 ? i + 1 : 0;
        duplicateZeros(data, 7);
        printf("zeros ");
        for (int i = 0; i < 7; ++i) printf("%d", data[i]);
        putchar('\n');
    }
}

static void tables(void) {
    for (int pair = 0; pair <= 64; ++pair) {
        char digits[] = {'2' + pair / 8, '2' + pair % 8, 0};
        if (pair == 64) digits[0] = 0;
        int n = -1;
        char **out = letterCombinations(digits, &n);
        printf("letters %d", n);
        for (int i = 0; i < n; ++i) {
            printf(" %s", out[i]);
            free(out[i]);
        }
        putchar('\n');
        free(out);
    }

    for (int k = 0; k < 9; ++k) {
        char board[9][9];
        char *rows[9];
        int cols[9];
        for (int i = 0; i < 9; ++i) {
            rows[i] = board[i];
            cols[i] = 9;
            for (int j = 0; j < 9; ++j) {
                int value = (i * 3 + i / 3 + j + k) % 9;
                board[i][j] = (i + j + k) % 4 == 0 ? '.' : '1' + value;
            }
        }
        solveSudoku(rows, 9, cols);
        printf("grid ");
        for (int i = 0; i < 9; ++i) fwrite(board[i], 1, 9, stdout);
        putchar('\n');
    }
}

int main(void) {
    buffers();
    tables();
    for (int k = 0; k < 4; ++k) {
        StockSpanner *stock = stockSpannerCreate();
        for (int day = 0; day < 64; ++day) {
            int price = 1 + (day * (day + 3) + k * day) % 37;
            printf("span %d\n", stockSpannerNext(stock, price));
        }
        stockSpannerFree(stock);
    }
    return 0;
}
