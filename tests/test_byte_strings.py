import subprocess

from harness import Harness


class ByteStrings(Harness):
    def test_search(self):
        self.compare(
            r"""
#include <stdio.h>
#include <string.h>
int main(void) {
    char text[] = "back:aa:aaa";
    char *last = strrchr(text, ':');
    char *first = strstr(text + 1, "aa");
    char *past = strrchr(text, 0);
    int empty = strstr(text+5, "") == text + 5;
    int missing = strstr(text, "aab") == NULL;
    if(!last || !first || !past) return 1;
    first[1] = 'Q';
    last[1] = 'Z';
    printf("%ld %ld %ld %d %d %s\n", last-text, first-text, past-text, empty, missing, text);
    return 0;
}
""",
            expected=b"7 5 11 1 1 back:aQ:Zaa\n",
        )

    def test_byte_ranges(self):
        self.compare(
            r"""
#include <stdio.h>
#include <string.h>
int main(void){
    unsigned char a[] = {0,255,255,1,0}, b[] = {0,255,1,9,0};
    char raw[] = {'X','Y','Z'};
    unsigned char *p = memchr(a+1,-1,2);
    if(!p) return 1;
    printf("%ld %d %d %d %zu %zu %zu\n",p-a, memcmp(a,b,3)>0, memcmp(a,b,2),
        memchr(a,1,3)==NULL, strnlen(raw, 3),strnlen("s",40),strnlen(raw,0));
    return 0;
}
""",
            cflags=["-D_DEFAULT_SOURCE"],
            expected=b"1 1 0 1 3 1 0\n",
        )

    def test_missing_terminator_stops_at_boundary(self):
        unit = self.translate(r"""
#include <string.h>
int main(void){ char text[2]={'a','b'}; return strnlen(text,4); }
""")
        result = subprocess.run([self.compile(unit)], capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"terminator", result.stderr)

    def test_byte_printing(self):
        self.compare(
            r"""
#include <stdio.h>
int main(void) {
    char message[] = {'a','b',(char)0xff};
    char out[7] = {0};
    int n = snprintf(out,sizeof out,"[%.*s:%02d]",3,message,45);
    int need = snprintf(NULL,0,"hello %s %c","ok",'!');
    int negative = -3;
    printf("%.3s|%d|%d|%d|%.*s\n",message,n,need,out[5],negative,"Test");
    fprintf(stderr,"error %.2s %c %d\n",message,0xff,5);
    return 0;
}
""",
            expected=b"ab\xff|8|10|52|Test\n",
        )

    def test_printf_arguments_run_before_output(self):
        self.compare(
            r"""
#include <stdio.h>
int next(void) { putchar('A'); return 42; }
int main(void) {
    printf("item=%s %d\n","k",next());
    return 0;
}
""",
            expected=b"Aitem=k 42\n",
        )

    def test_no_punning(self):
        bad = self.translate(
            r"""
#include <string.h>
int cmp(int *a, int *b) {return memcmp(a,b,sizeof(int));}
""",
            status=1,
        )
        self.assertIn("byte", bad["diagnostic"])
