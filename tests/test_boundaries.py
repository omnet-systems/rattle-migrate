"""Small defined programs for pointer lifetime and conversion boundaries."""

from harness import Harness


class Boundaries(Harness):
    def test_rebinding(self):
        self.compare(
            r"""
#include <stdio.h>

int main(void) {
    int a[4] = {10, 20, 30, 40};
    int b[3] = {100, 200, 300};
    int *p = NULL;
    int sum = 0;

    p = a;
    sum += *p;
    p = a + 2;
    *p += 5;
    sum += *p;

    p = b + 1;
    *p -= 50;
    sum += *p;

    p = NULL;
    printf("%d %d %d %d\n", sum, a[2], b[1], p == NULL);
    return 0;
}
""",
            expected=b"195 35 150 1\n",
        )

    def test_handoff(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>

static int *make_buf(size_t n) {
    int *buf = (int *)calloc(n, sizeof(int));
    if (buf == NULL) {
        return NULL;
    }
    buf[0] = 7;
    buf[n - 1] = 13;
    return buf;
}

int main(void) {
    int *owner = make_buf(4);
    if (owner == NULL) {
        return 1;
    }
    int *moved = owner;
    owner = NULL;

    moved[1] = moved[0] + moved[2] + moved[3];
    int total = moved[0] + moved[1] + moved[2] + moved[3];
    free(moved);
    moved = NULL;

    printf("%d %d %d\n", total, owner == NULL, moved == NULL);
    return 0;
}
""",
            expected=b"40 1 1\n",
        )

    def test_context(self):
        self.compare(
            r"""
#include <stdio.h>

typedef int (*fold_fn)(int elem, void *ctx);

typedef struct {
    int factor;
    int acc;
} ScaleCtx;

static int scale_and_sum(int elem, void *ctx) {
    ScaleCtx *s = (ScaleCtx *)ctx;
    s->acc += elem * s->factor;
    return s->acc;
}

static int run_fold(const int *arr, size_t n, fold_fn cb, void *ctx) {
    int last = 0;
    if (cb == NULL) {
        return -1;
    }
    for (size_t i = 0; i < n; i++) {
        last = cb(arr[i], ctx);
    }
    return last;
}

int main(void) {
    int data[4] = {2, 3, 5, 7};
    ScaleCtx ctx = {3, 1};
    int r1 = run_fold(data, 4, scale_and_sum, &ctx);
    int r2 = run_fold(data, 4, NULL, &ctx);
    printf("%d %d %d\n", r1, ctx.acc, r2);
    return 0;
}
""",
            expected=b"52 52 -1\n",
        )

    def test_labels(self):
        self.compare(
            r"""
#include <stdio.h>
#include <string.h>

static const char *pick_label(int flag) {
    return flag ? "alpha-beta" : "gamma";
}

int main(void) {
    const char *s = pick_label(1);
    const char *tail = s + 6;
    size_t len_full = strlen(s);
    size_t len_tail = strlen(tail);
    int cmp = strcmp(tail, "beta") == 0;

    s = pick_label(0);
    printf("%zu %zu %d %c %s\n", len_full, len_tail, cmp, s[0], tail);
    return 0;
}
""",
            expected=b"10 4 1 g beta\n",
        )

    def test_resize(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>

int main(void) {
    int *buf = (int *)malloc(2 * sizeof(int));
    if (buf == NULL) {
        return 1;
    }
    buf[0] = 11;
    buf[1] = 22;

    int *alias = buf + 1;
    size_t saved_off = (size_t)(alias - buf);
    int before = *alias;

    int *grown = (int *)realloc(buf, 4 * sizeof(int));
    if (grown == NULL) {
        free(buf);
        return 1;
    }
    buf = grown;
    alias = buf + saved_off;
    buf[2] = 33;
    buf[3] = 44;

    int after = *alias + buf[3];
    free(buf);
    buf = NULL;

    int fallback = 99;
    alias = &fallback;
    printf("%d %d %d\n", before, after, *alias);
    return 0;
}
""",
            expected=b"22 66 99\n",
        )

    def test_promotion(self):
        self.compare(
            r"""
#include <stdint.h>
#include <stdio.h>

int main(void) {
    uint8_t u8 = 200;
    int8_t s8 = -100;
    int16_t s16 = -30000;

    int promo_diff = s8 - u8;
    int promo_prod = (int)u8 * s8;

    uint32_t u32 = 10u;
    uint32_t wrap = u32 - 25u;

    int32_t near_min = INT32_MIN + 1;
    int32_t neg_ok = -near_min;
    int32_t s16_sub = (int32_t)s16 - 5000;

    printf("%d %d %lu %ld %ld\n",
           promo_diff, promo_prod, (unsigned long)wrap, (long)neg_ok, (long)s16_sub);
    return 0;
}
""",
            expected=b"-300 -20000 4294967281 2147483647 -35000\n",
        )

    def test_one_past(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>

static int sum_range(const int *begin, const int *end) {
    int sum = 0;
    for (const int *p = begin; p < end; p++) {
        sum += *p;
    }
    return sum;
}

int main(void) {
    size_t cap = 5;
    int *buf = (int *)malloc(cap * sizeof(int));
    if (buf == NULL) {
        return 1;
    }
    for (size_t i = 0; i < cap; i++) {
        buf[i] = (int)(i + 1) * 10;
    }

    const int *end = buf + cap;
    int full = sum_range(buf, end);
    int empty = sum_range(end, end);
    size_t span = (size_t)(end - (buf + 2));

    free(buf);
    printf("%d %d %zu\n", full, empty, span);
    return 0;
}
""",
            expected=b"150 0 3\n",
        )

    def test_overlap(self):
        self.compare(
            r"""
#include <stdio.h>

static void shift_add(int *dst, const int *src, size_t n) {
    for (size_t i = 0; i < n; i++) {
        dst[i] = dst[i] + src[i];
    }
}

int main(void) {
    int buf[6] = {1, 2, 3, 4, 5, 6};
    shift_add(buf + 2, buf + 1, 4);
    printf("%d %d %d %d %d %d\n", buf[0], buf[1], buf[2], buf[3], buf[4], buf[5]);
    return 0;
}
""",
            expected=b"1 2 5 9 14 20\n",
        )

    def test_resize_stale_alias(self):
        import subprocess

        # The C use would be undefined. Exercise only the generated candidate.
        item = self.translate(r"""
#include <stdlib.h>
int main(void) {
    int *p=calloc(2,sizeof(int));
    if(!p)return 2;
    int *stale=p;
    int *q=realloc(p,8*sizeof(int));
    if(!q)return 3;
    return stale[0];
}
""")
        exe = self.compile(item)
        result = subprocess.run([exe], capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"out of bounds", result.stderr)

    def test_reallocate_in_place(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>
int main(void) {
    int *x=NULL;
    x=realloc(x,4*sizeof(int));
    if(!x)return 2;
    x[0]=12;
    x=realloc(x,2*sizeof(int));
    if(!x)return 3;
    printf("%d\n",x[0]);
    free(x);
    return 0;
}
""",
            expected=b"12\n",
        )

    def test_inline_owned_result(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int calls;
char *word(void) {
    ++calls;
    char *p = calloc(2,1);
    if(!p)return NULL;
    p[0]='k';
    return p;
}
int main(void) {
    int matches=strcmp(word(),"k")==0;
    printf("%d %d\n",matches,calls);
    return 0;
}
""",
            expected=b"1 1\n",
        )

    def test_literal_storage(self):
        self.compare(
            r"""
#include <stdio.h>
int main(void) {
    char *p="abc";
    char *q=p+1;
    p="def";
    printf("%c %c %s\n",p[0],q[0],q);
    return 0;
}
""",
            expected=b"d b bc\n",
        )
        self.translate('int f(void){char *s="xyz";s[0]=1;return s[0];}', status=1)

    def test_legacy_string_parameter(self):
        self.compare(
            r"""
#include <stdio.h>
#include <string.h>
int count(char *s) {return strlen(s)+s[1];}
int main(void){printf("%d\n",count("ab"));return 0;}
""",
            expected=b"100\n",
        )
        item = self.translate(
            'void change(char *s){s[0]=0;} int main(void){change("abc");return 0;}', status=1
        )
        self.assertNotIn("output", item)

    def test_persistent_string(self):
        source = r"""
#include <stdio.h>
static const char *title="report";
const char *name(void){return title;}
int main(void){
    const char *s=name();
    printf("%s %s %zu\n",s,title+2,sizeof(title));
    return 0;
}
"""
        self.compare(source, expected=b"report port 8\n")
        self.translate(source.replace("return title;", 'title="other";return title;'), status=1)
