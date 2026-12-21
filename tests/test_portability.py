from harness import Harness

PROGRAMS: dict[str, str] = {
    "typedefs": """\
#include <stdio.h>

typedef int Counter;
typedef long Distance;
typedef struct {
    Counter steps;
    Distance meters;
} WalkStats;

static WalkStats add_walk(WalkStats stats, Counter steps, Distance meters) {
    WalkStats next;
    next.steps = stats.steps + steps;
    next.meters = stats.meters + meters;
    return next;
}

int main(void) {
    WalkStats total = {0, 0};
    total = add_walk(total, 120, 90);
    total = add_walk(total, 85, 64);
    printf("%d %ld\\n", total.steps, total.meters);
    return 0;
}
""",
    "macros": """\
#include <stdio.h>

#define BASE_OFFSET 10
#define SCALE_FACTOR 3
#define DOUBLE(x) ((x) * 2)
#define CLAMP_MIN(x, lo) ((x) < (lo) ? (lo) : (x))

int main(void) {
    int a = 4;
    int b = -5;
    int scaled = DOUBLE(a + BASE_OFFSET) * SCALE_FACTOR;
    int clamped_a = CLAMP_MIN(a, 0);
    int clamped_b = CLAMP_MIN(b, 0);
    printf("%d %d %d\\n", scaled, clamped_a, clamped_b);
    return 0;
}
""",
    "bool_logic": """\
#include <stdbool.h>
#include <stdio.h>

static bool is_valid_range(int value, int lo, int hi) {
    return value >= lo && value <= hi;
}

int main(void) {
    bool a = is_valid_range(5, 1, 10);
    bool b = is_valid_range(15, 1, 10);
    bool c = !b && (a || b);
    int flag = c ? 1 : 0;
    printf("%d %d %d %d\\n", a ? 1 : 0, b ? 1 : 0, c ? 1 : 0, flag);
    return 0;
}
""",
    "enum_switch_fallthrough": """\
#include <stdio.h>

enum Stage {
    STAGE_START = 1,
    STAGE_MIDDLE,
    STAGE_END
};

static int score_stage(enum Stage stage) {
    int score = 0;
    switch (stage) {
        case STAGE_START:
            score += 10;
        case STAGE_MIDDLE:
            score += 5;
            break;
        case STAGE_END:
            score += 20;
            break;
        default:
            score += 1;
            break;
    }
    return score;
}

int main(void) {
    int s1 = score_stage(STAGE_START);
    int s2 = score_stage(STAGE_MIDDLE);
    int s3 = score_stage(STAGE_END);
    printf("%d %d %d\\n", s1, s2, s3);
    return 0;
}
""",
    "do_while_continue": """\
#include <stdio.h>

int main(void) {
    int i = 0;
    int odd_sum = 0;
    do {
        i += 1;
        if (i % 2 == 0) {
            continue;
        }
        odd_sum += i;
    } while (i < 10);

    int once = 0;
    do {
        once += 42;
    } while (0);

    printf("%d %d %d\\n", i, odd_sum, once);
    return 0;
}
""",
    "nested_loops": """\
#include <stdio.h>

int main(void) {
    int sum = 0;
    int hits = 0;
    for (int row = 1; row <= 5; row += 1) {
        for (int col = 1; col <= 5; col += 1) {
            if (col == 2) {
                continue;
            }
            if (row + col > 7) {
                break;
            }
            sum += row * 10 + col;
            hits += 1;
        }
    }
    printf("%d %d\\n", sum, hits);
    return 0;
}
""",
    "arrays_and_pointers": """\
#include <stdio.h>

int main(void) {
    int nums[6] = {3, 1, 4, 1, 5, 9};
    int *p = nums;
    int *end = nums + 6;
    int idx = 0;
    while (p < end) {
        *p = *p + idx;
        p += 1;
        idx += 1;
    }

    int sum = 0;
    for (int i = 0; i < 6; i += 1) {
        sum += nums[i];
        printf("%d ", nums[i]);
    }
    printf("| %d\\n", sum);
    return 0;
}
""",
    "simple_structs": """\
#include <stdio.h>

struct Point {
    int x;
    int y;
};

static struct Point make_point(int x, int y) {
    struct Point pt = {x, y};
    return pt;
}

static void translate(struct Point *pt, int dx, int dy) {
    pt->x += dx;
    pt->y += dy;
}

int main(void) {
    struct Point a = make_point(4, 7);
    struct Point b = a;
    translate(&b, -2, 5);
    printf("%d %d | %d %d\\n", a.x, a.y, b.x, b.y);
    return 0;
}
""",
    "strings_chars_globals": """\
#include <stdio.h>

static int g_upper_count = 0;
int g_shift = 1;

static void inspect_and_shift(char *buf) {
    for (int i = 0; buf[i] != '\\0'; i += 1) {
        char c = buf[i];
        if (c >= 'A' && c <= 'Z') {
            g_upper_count += 1;
        } else if (c >= 'a' && c <= 'y') {
            buf[i] = (char)(c + g_shift);
        }
    }
}

int main(void) {
    const char *label = "result";
    char text[16] = "AbCde";
    inspect_and_shift(text);
    printf("%s:%s:%d\\n", label, text, g_upper_count);
    return 3;
}
""",
    "floating_point": """\
#include <stdio.h>

static double weighted_average(double a, double b) {
    return (a * 3.0 + b) / 4.0;
}

int main(void) {
    double x = 2.5;
    double y = 6.5;
    double avg = weighted_average(x, y);
    double diff = y - avg;
    int whole = (int)avg;
    int greater = diff > 2.0 ? 1 : 0;
    printf("%.2f %.2f %d %d\\n", avg, diff, whole, greater);
    return 0;
}
""",
}


class TestPortability(Harness):
    def test_differential_programs(self):
        for name, source in PROGRAMS.items():
            with self.subTest(program=name):
                self.compare(source)
