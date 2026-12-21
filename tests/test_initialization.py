from harness import Harness


class SequentialInitialization(Harness):
    def test_full_initialization_in_strict_mode(self):
        item = self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>
int *copy(int *values,int n) {
    int *p=malloc(sizeof *p*n);
    if(!p)return NULL;
    int sum=0;
    for(int i=0;i<n;++i){
        sum+=values[i];
        p[i]=sum;
    }
    return p;
}
int main(void) {
    int a[]={3,6,10};
    int *b=copy(a,3);
    if(!b)return 2;
    int i;
    int *c=(int *)malloc(3*sizeof(int));
    if(!c)return 3;
    for(i=0;i<3;i++)c[i]=b[i]*2;
    printf("%d %d %d %d\n",c[0],c[1],c[2],i);
    free(c);free(b);return 0;
}
""",
            "--mode",
            "error",
            expected=b"6 18 38 3\n",
        )
        self.assertFalse(item.get("repairs"))
        code = (self.out / item["output"]).read_text()
        self.assertIn(".push(", code)
        self.assertNotIn(".resize(", code)

    def test_partial_or_ambiguous_initialization_still_requires_repair(self):
        for fill in (
            "for(int i=1;i<n;i++)p[i]=i;",
            "for(int i=0;i<n;i++){if(i)p[i]=i;}",
            "for(int i=0;i<n;i++){if(i==1)continue;p[i]=i;}",
            "for(int i=0;i<n;i++){if(i>0)break;p[i]=i;}",
            "for(int i=0;i<n;i++){p[n-1-i]=i;}",
            "n--;for(int i=0;i<n;i++)p[i]=i;",
            "int *j=&n;*j=0;for(int i=0;i<n;i++)p[i]=i;",
            "for(int i=0;i<n;i++){p[i]=i;i++;}",
            "for(int i=0;i<n;i++){p[i]=p[i]+1;}",
            "int *q=p;for(int i=0;i<n;i++){p[i]=i;}",
        ):
            with self.subTest(fill=fill):
                item = self.translate(
                    "#include <stdlib.h>\nint *f(int n){int *p=malloc(n*sizeof(int));"
                    + fill
                    + "return p;}",
                    "--mode",
                    "error",
                    status=1,
                )
                self.assertRegex(item["diagnostic"], "malloc|Wfor-loop-analysis")


class RecordInitialization(Harness):
    def test_complete_zero_initializer_across_units(self):
        files = {
            "pair.h": """typedef struct {unsigned index; int a[3];} Pair;
void prepare(Pair *p);""",
            "init.c": """#include "pair.h"
void prepare(Pair *p){
    for (unsigned i=0;i<3u;i++)p->a[i]=0;
    p->index=0;
}""",
            "main.c": r"""#include "pair.h"
#include <stdio.h>
int main(void){
    Pair value;
    int add=7;
    prepare(&value);
    value.a[value.index]+=add;
    printf("%d %d %u\n",value.a[0],value.a[2],value.index);
    return 0;
}
""",
        }
        item = self.compare(files, "--project", "--mode", "error", expected=b"7 0 0\n")
        self.assertFalse(item.get("repairs"))
        self.assertIn("prepare", str(item["warnings"]))
        self.assertNotIn("prepare(&", (self.out / item["output"]).read_text())

    def test_partial_or_effectful_initializer_is_not_folded(self):
        for body in (
            "p->n=0;",
            "p->n=0;for(int i=0;i<1;++i)p->a[i]=0;",
            "p->n=0;for(int i=1;i<2;++i)p->a[i]=0;",
            "p->n=0;for(int i=0;i<2;++i)p->a[0]=0;",
            "p->n=0;for(int i=0;i<3;++i)p->a[i]=0;",
            "p->n=0;for(int i=0;i<2;++i)p->a[i]=0;counter++;",
            "p->n=counter++;for(int i=0;i<2;++i)p->a[i]=0;",
        ):
            with self.subTest(body=body):
                item = self.translate(
                    "int counter;typedef struct {int n;int a[2];} Pair;void prep(Pair*p){"
                    + body
                    + "} int f(void){Pair pair;prep(&pair);return pair.n;}",
                    "--mode",
                    "error",
                    "--frontend",
                    "clang",
                    status=1,
                )
                self.assertEqual(item["status"], "review")
