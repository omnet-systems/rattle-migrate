from harness import Harness


class ControlFlow(Harness):
    def test_null_expressions_still_run_side_effects(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stddef.h>
int present(const int *p){return p != NULL;}
int main(void){
    int x=42;
    int n=0;
    int eq = (&x == (++n, (const int *)0));
    int arg=present((++n, (const int *)0));
    printf("%d %d %d\n",n,eq,arg);
    return 0;
}
""",
            expected=b"2 0 0\n",
        )

    def test_review_ambiguous_storage(self):
        cases = [
            (
                """int pick(const int *a, const int *b, int skip) {
                    const int *p = a;
                    if (skip) goto done;
                    p = b;
                done:
                    return *p;
                }""",
                "storage origins",
            ),
            (
                """#include <stdlib.h>
                int f(int condition) {
                    int *p = calloc(1, sizeof(int));
                    if (!p) return -1;
                    *p=1;
                    int *q=p;
                    if(condition) {p=calloc(1,sizeof(int)); if(p) *p=2;}
                    return *q;
                }""",
                "allocation",
            ),
            (
                "int f(void){int p[2][2]={{2,3},{4,5}};int i=0;int v=*(p[i++]+1);return i+v;}",
                "side effects",
            ),
            (
                "int f(void){int p[2][2]={{2,3},{4,5}};int i=0;int v=p[i++]!=0;return 10*i+v;}",
                "side effects",
            ),
        ]
        for source, reason in cases:
            with self.subTest(source=source):
                record = self.translate(source, status=1)
                self.assertIn(reason, record["diagnostic"])

    def test_realloc_null_cursor_is_fresh(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
int main(void){
    int *a=calloc(3,sizeof *a);
    if(!a) return 1;
    a[0]=33;
    int *old=a;
    a=NULL;
    int *next=realloc(a,3*sizeof *a);
    if(!next)return 2;
    next[0]=11;
    printf("%d %d\n",old[0],next[0]);
    free(old);
    free(next);
    return 0;
}
""",
            expected=b"33 11\n",
        )

    def test_persistent_locals(self):
        self.compare(
            r"""
#include <stdio.h>
static int count(void){static int counter;return ++counter;}
int main(void){int a=count();int b=count();printf("%d %d\n",a,b);return 0;}
""",
            expected=b"1 2\n",
        )
        self.translate(
            "#include <stddef.h>\nint test(void){static int *s=NULL; return s==NULL;}", status=1
        )
