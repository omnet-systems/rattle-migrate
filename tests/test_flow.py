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

    def test_loop_comparison_uses_the_previous_iteration_offset(self):
        self.compare(
            r"""
#include <stdio.h>
int main(void) {
    int a[4]={0},*p=NULL,count=0;
    for(int i=0;i<4;i++){
        if(p==a+2)count++;
        p=a+i;
    }
    printf("%d\n",count);
    return 0;
}
""",
            expected=b"1\n",
        )

    def test_while_condition_does_not_conflate_non_null_positions(self):
        self.compare(
            r"""
#include <stdio.h>
int main(void){
    int a[4]={0},*end=a+2,*p=NULL,i=0;
    while(p!=end && i<4)p=a+i++;
    printf("%d\n",i);
    return 0;
}
""",
            expected=b"3\n",
        )

    def test_unknown_cross_array_origins_are_not_equal_offsets(self):
        self.translate(
            """#include <stddef.h>
            int f(void){
                int a[2]={0},b[2]={0},*p=NULL,n=0;
                for(int i=0;i<2;i++){if(p==a)n++;p=b;}
                return n;
            }""",
            status=1,
        )

    def test_two_loop_cursors_retain_distinct_offsets(self):
        self.compare(
            r"""#include <stdio.h>
            int main(void){
                int a[2]={0}, *p=NULL,*q=NULL,n=0;
                for(int i=0;i<2;i++){if(p==q)n++;p=a;q=a+1;}
                printf("%d\n",n); return 0;
            }""",
            expected=b"1\n",
        )

    def test_unresolved_loop_return_cannot_be_assumed_null(self):
        self.translate(
            """#include <stddef.h>
            int *start(int *a){return a;}
            int read_or_zero(int *p){return p ? *p : 0;}
            int f(void){
                int a[]={1},*p=NULL,n=0;
                for(int i=0;i<2;i++){n+=read_or_zero(p);p=start(a);}
                return n;
            }""",
            status=1,
        )

    def test_overwritten_cursor_in_final_loop(self):
        self.compare(
            r"""
#include <stdio.h>
#include <string.h>
char *choose(int k){return k%2 ? "abc" : "z";}
int main(void) {
    char buffer[]="ok",*p;
    p=buffer;
    while(*p)p++;
    int n=p-buffer;
    for(int i=0;i<3;i++){
        p=choose(i);
        n+=strlen(p);
        printf("%c",*p);
    }
    printf("%d\n",n);
    return 0;
}
""",
            expected=b"zaz7\n",
        )

    def test_ambiguous_loop_backing_store(self):
        for body in (
            "for(int i=0;i<n;i++){p=choose();}return *p;",
            "for(int i=0;i<n;i++){x+=*p;p=choose();}return x;",
            "while(*p){p=choose();x++;}return x;",
            "while(n--){for(int i=0;i<n;i++){x+=*p;} while(x--){p=choose();}}return x;",
        ):
            self.translate(
                'char *choose(void){return "abc";}int f(char *s,int n){int x=0;char *p=s;'
                + body
                + "}",
                status=1,
            )

    def test_loop_carried_cursor_passed_to_nullable_callee(self):
        self.compare(
            r"""
#include <stdio.h>
int read_or_zero(const int *p) {return p ? *p : 0;}
int main(void){
    int a[]={2,4,8},*p=NULL;
    for(int i=0;i<3;i++){
        printf("%d ",read_or_zero(p));
        p=a+i;
    }
    printf("%d\n",read_or_zero(p));
    return 0;
}
""",
            expected=b"0 2 4 8\n",
        )

    def test_loop_carried_cursor_with_uncertain_storage(self):
        self.translate(
            """#include <stddef.h>
            int read_or_zero(const int *p){return p ? *p : 0;}
            int f(int n){
                int a[]={1}, b[]={2}, *p=NULL, sum=0;
                for(int i=0;i<n;i++){
                    sum+=read_or_zero(p);
                    if(i==0)p=a;
                    else p=b;
                }
                return sum;
            }""",
            status=1,
        )

    def test_nullable_offsets_forwarded_inside_loop_condition(self):
        self.compare(
            r"""
#include <stdio.h>
int done(int *p){return p && *p==3;}
int main(void){
    int a[]={1,3,2},*p=NULL,i=0;
    while(!done(p) && i<3)p=&a[i++];
    printf("%d\n",i);
    return 0;
}
""",
            expected=b"2\n",
        )
