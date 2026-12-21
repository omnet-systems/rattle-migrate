import subprocess

from harness import Harness


class Callbacks(Harness):
    def test_arithmetic_callback(self):
        self.compare(
            r"""
#include <stdio.h>
typedef int (*operation)(int,int);
int add(int x,int y){return x+y;}
int sub(int x,int y){return x-y;}
int combine(operation fn,int x,int y){return fn?fn(x,y):0;}
int main(void){
    printf("%d %d %d\n",combine(add,3,7),combine(sub,3,7),combine(NULL,3,7));
    return 0;
}
""",
            expected=b"10 -4 0\n",
        )

    def test_reader_callback(self):
        item = self.translate(
            r"""
#include <stddef.h>
typedef char *(*reader)(char *,int,void *);
int one(reader next, void *stream){
    char bytes[5]={0};
    if(!next || !stream) return -1;
    if(next(bytes,5,stream)==NULL) return -2;
    return bytes[0];
}
""",
            "--function",
            "one",
        )
        exe = self.compile(
            item,
            """
fn get(b:&mut [i8], n:i32, data:&mut [u8])->Option<usize> {
    if data.is_empty() || n<2 {return None;}
    b[0]=data[0] as i8;
    b[1]=0;
    Some(0)
}
fn main(){
    assert_eq!(one(None,None),-1);
    assert_eq!(one(Some(get),Some(&mut [])),-2);
    assert_eq!(one(Some(get),Some(&mut [55])),55);
}
""",
        )
        subprocess.run([exe], timeout=5, check=True)

    def test_known_return_origin(self):
        self.compare(
            r"""
#include <stdio.h>
char *trim(char *s,char *end){
    while(end>s && end[-1]==' ')*--end=0;
    return s;
}
char *skip(const char *s){while(*s==' ')s++;return (char*)s;}
int main(void){
    char line[]="   abc   ";
    char *start=trim(skip(line),line+9);
    *start='A';
    printf("[%s]\n",start);
    return 0;
}
""",
            "--function",
            "main",
            expected=b"[Abc]\n",
        )

    def test_ambiguous_results(self):
        self.translate("int *f(int *a,int *b,int n){return n?a:b;}", "--function", "f", status=1)
        self.translate("int f(void *p){return *(int *)p;}", "--function", "f", status=1)

    def test_qsort_checked_borrows(self):
        item = self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>
struct Point {int x; int y;};
static int integer(const void *a,const void *b) {
    return *(int *)a - *(int *)b;
}
static int by_x(const void *a,const void *b) {
    const struct Point *x=a, *y=b;
    return (x->x > y->x) - (x->x < y->x);
}
int main(void) {
    int a[]={100,-2,4,2,1,2};
    struct Point p[3]={{3,8},{1,7},{2,6}};
    qsort(a+1,5,sizeof(*a),integer);
    qsort(p,3,sizeof p[0],by_x);
    for(int i=0;i<6;i++)printf("%d ",a[i]);
    printf("| %d %d %d\n",p[0].y,p[1].y,p[2].y);
    return 0;
}
""",
            expected=b"100 -2 1 2 2 4 | 7 6 8\n",
        )
        self.assertIn("qsort", str(item["warnings"]))

    def test_qsort_rejects_mixed_representations_and_writes(self):
        for cast in ("return *(const long *)a;", "*(int *)a=1; return 0;"):
            item = self.translate(
                "#include <stdlib.h>\nint cmp(const void *a,const void *b){"
                + cast
                + "} void f(int *p){ qsort(p,3,sizeof *p,cmp); }",
                status=1,
            )
            self.assertEqual(item["status"], "review")

    def test_qsort_checks_width(self):
        item = self.translate(r"""
#include <stdlib.h>
int cmp(const void *a,const void *b) {
    return *(const int*)a - *(const int*)b;
}
void test(int *a, size_t width){qsort(a,2,width,cmp);}
""")
        exe = self.compile(item, "fn main(){test(&mut [4,3],8);}")
        result = subprocess.run([exe], capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"qsort element size", result.stderr)

    def test_typed_sort_adapter(self):
        # Calling a typed comparator through a cast is not portable C.
        # Compare the repaired port with a correctly typed C adapter.
        source = r"""
#include <stdio.h>
#include <stdlib.h>
int cmp(const int *a,const int *b){return (*a>*b)-(*a<*b);}
#ifdef ADAPTER
int adapter(const void *a,const void *b){return cmp(a,b);}
#define CMP adapter
#else
#define CMP ((int (*)(const void *, const void *))cmp)
#endif
int main(void){
    int a[]={4,1,4,-5,2};
    qsort(a,5,sizeof *a,CMP);
    for(int i=0;i<5;i++)printf("%d ",a[i]);
    return 0;
}
"""
        item = self.compare(source, cflags=("-DADAPTER",), expected=b"-5 1 2 4 4 ")
        self.assertIn("qsort", str(item["repairs"]))
        self.translate(source, "--mode", "error", status=1)

    def test_sort_adapter_checks_element_type(self):
        self.translate(
            """#include <stdlib.h>
            int compare(const long *x,const long *y){return *x - *y;}
            void test(int *a){
                qsort(a,2,sizeof *a,(int (*)(const void *,const void *))compare);
            }""",
            status=1,
        )
