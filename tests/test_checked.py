import subprocess
import sys
from pathlib import Path

from harness import Harness


class CheckedTranslation(Harness):
    def test_captured_storage(self):
        self.compare(
            r"""
#include <stdio.h>
struct Item {int number;};
int read_first(const struct Item *s){ const int *p=&s->number; return *p; }
int main(void) {
    int a[2][2]={{1,2},{3,4}};
    int i=0;
    int *row=a[i++];
    int *p=(int[]){5,6};
    p[1]=9;
    const struct Item s={17};
    printf("%d %d %d %d %lu\n",i,*row,p[1],read_first(&s),sizeof(int *[4]));
    return 0;
}
""",
            expected=b"1 1 9 17 32\n",
        )

    def test_nullable(self):
        self.compare(
            r"""
#include <stddef.h>
#include <stdio.h>
int present(const int *p) {return p && *p;}
int missing(const int *p) {return !p || *p==0;}
int main(void){
    int x=7;
    printf("%d %d %d %d\n",present(NULL),present(&x),missing(NULL),missing(&x));
    return 0;
}
""",
            expected=b"0 1 1 0\n",
        )

    def test_heap_and_aliases(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>
void bump(int *first, int *second) {
    *first += 2;
    *second += *first;
}
int main(void){
    int *a=calloc(4,sizeof(*a));
    if(!a) return 1;
    a[1]=7;
    bump(a+1,&a[1]);
    bump(&a[1],&a[0]);
    a[a[2]]=a[1]+1;
    printf("%d %d\n",a[0],a[1]);
    free(a);
    return 0;
}
""",
            expected=b"21 20\n",
        )

    def test_scanf(self):
        item = self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>
int main(void){
    int n; long sum=0;
    if(scanf("%d",&n)!=1 || n<0 || n>20)return 2;
    int *data=malloc(sizeof(int)*n);
    if (!data) return 3;
    for(int i=0;i<n;++i) {
        if(scanf("%d",&data[i])!=1) return 4;
        sum+=data[i];
    }
    char label[8];
    if(scanf("%7s",label)==1)printf("%s %ld\n",label,sum);
    free(data);
    return 0;
}
""",
            stdin=b"4 9 -8 77 2 total\n",
            expected=b"total 80\n",
        )
        self.assertIn("malloc", str(item["repairs"]))

    def test_random_sequence(self):
        if not sys.platform.startswith("linux"):
            self.skipTest("glibc target")
        self.compare(r"""
#include <stdlib.h>
#include <stdio.h>
int main(void){
    unsigned seeds[]={0,1,77,2147483648U,4294967295U};
    for(int i=0;i<5;i++) {
        srand(seeds[i]);
        for(int j=0;j<100;j++)printf("%d\n",rand());
    }
    return 0;
}
""")

    def test_argv(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>
int main(int argc,char **argv) {
    if(argc!=3)return 2;
    printf("%s %d\n",argv[1],atoi(argv[2])+1);
    return 3;
}
""",
            args=["hello", " -13x"],
            expected=b"hello -12\n",
        )

    def test_control(self):
        self.compare(r"""
#include <stdio.h>
int main(void){
    int c_old=0, c_rhs=3, c_place=1;
    for (int i=0;i<10;i++){
        switch((unsigned)i) {
        case 0: continue;
        case 1: c_old+=c_rhs;
        case 2: c_old+=c_place; break;
        default: if (i==7)goto done; break;
        }
        ++c_old;
    }
done:
    printf("%d\n",c_old);
    return 0;
}
""")

    def test_project(self):
        source = Path("examples/sensors/input")
        files = {p.name: p.read_text() for p in source.iterdir() if p.suffix in (".c", ".h")}
        result = self.compare(
            files,
            "--project",
            expected=(
                b"init: added=0 fill=0 avg=0\n"
                b"batch1: added=3 acc=3 rej=1 fill=3 avg=24 min=20 max=28\n"
                b"batch2: added=4 acc=7 rej=2 fill=4 head=3 avg=25 min=-8 max=40\n"
            ),
        )
        self.assertEqual(result["inputs"], ["main.c", "sensor_stream.c", "sensor_window.c"])

    def test_project_state_and_linkage(self):
        self.compare(
            {
                "public/types.h": """#pragma once
struct Point {int x,y;};
extern int total;
void push(struct Point a);
""",
                "a.c": """#include <types.h>
int total=3;
static int value(void){return STEP;}
void push(struct Point a){total+=a.x + a.y + value();}
""",
                "b.c": """#include <types.h>
#include <stdio.h>
static int value(void){static int v=2; return v++;}
int main(void){
    struct Point p={value(),4};
    push(p);
    printf("%d %d",total,value());
    return 0;
}
""",
            },
            "--project",
            "-Ipublic",
            "-DSTEP=9",
            cflags=["-I", self.src / "public", "-DSTEP=9"],
            expected=b"18 3",
        )

    def test_review_instead_of_dangling_storage(self):
        for text in (
            "int *escape(void) {int n=1;return &n;}",
            "int f(volatile int *p){return *p;}",
            "int f(const int *p){int *q=(int*)p; *q=5;return *q;}",
            "int f(int *p){return (int)(unsigned long)p;}",
            "int f(int *a,int *b,int n){int *p=a;if(n)p=b;return p[1];}",
            "struct A{int *data[3];}; int f(struct A a){return 0;}",
            "#include <stdlib.h>\nint f(void){int *a=calloc(3,4);int *b=a;free(a);return b[0];}",
            "int f(int x){return x++ + x;}",
        ):
            with self.subTest(text=text):
                item = self.translate(text, "--frontend", "clang", status=1)
                self.assertEqual(item["status"], "review")
                self.assertTrue(item["diagnostic"])
                self.assertNotIn("output", item)
                self.assertFalse((self.out / "units").exists())

    def test_no_outside_include(self):
        outside = self.root / "outside.h"
        outside.write_text("#define VALUE 333\n")
        (self.src / "link.h").symlink_to(outside)
        for include in ["../outside.h", str(outside), "link.h"]:
            with self.subTest(include=include):
                item = self.translate(
                    f'#include "{include}"\nint f(void){{return VALUE;}}', status=1
                )
                self.assertEqual(item["status"], "review")
                self.assertNotIn("333", item["diagnostic"])

    def test_modes(self):
        code = "int f(void){int data[4];data[0]=3;return data[0];}"
        fixed = self.translate(code)
        self.assertIn("zero-initialized", str(fixed["repairs"]))
        refused = self.translate(code, "--mode", "error", status=1)
        self.assertIn("zero-initialized", refused["diagnostic"])

    def test_bounds_checks_survive_optimization(self):
        # Do not execute undefined C. Exercise the generated safe interface only.
        for code, driver, reason in [
            ("int f(const int *p,int i){return p[i];}", "f(&[1], 3)", "out of bounds"),
            ("int f(int *p){return *(p-1);}", "f(&mut [1])", "outside buffer"),
            ("int f(int n){return n+1;}", "f(i32::MAX)", "signed C overflow"),
        ]:
            with self.subTest(code=code):
                item = self.translate(code, "--frontend", "clang")
                exe = self.compile(item, "fn main(){let _=" + driver + ";}")
                result = subprocess.run([exe], capture_output=True, timeout=5)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr.decode())

    def test_prefix_and_aliased_helper(self):
        self.compare(
            r"""
#include <stdio.h>
int move(int *slot, int *other) {
    slot[-1]+=*other;
    return slot[-1];
}
int *previous(int *p) { return p-1; }
int main(void) {
    int a[]={4,8,12};
    int n=move(&a[1],&a[2]);
    int *p=previous(a+2);
    printf("%d %d %d",n,*p,a[0]);
    return 0;
}
""",
            expected=b"16 8 16",
        )

    def test_memory_and_ctype(self):
        self.compare(
            r"""
#include <stdio.h>
#include <string.h>
#include <ctype.h>
int main(void){
    char text[16];
    strcpy(text,"ab");
    strcat(text,"19");
    char data[10];
    strncpy(data,text,10);
    int x[4]={1,2,3,4};
    memmove(&x[1],x,3*sizeof(int));
    int y[4];
    memcpy(y,x,sizeof x);
    memset(y+1,0,2*sizeof y[0]);
    int digit=isdigit(data[2])!=0;
    int upper=toupper(data[0]);
    printf("%d %s %c %d %d %d %d %d", strcmp(text,data),text,upper,
           digit,y[0],y[1],y[2],y[3]);
    return 0;
}
""",
            expected=b"0 ab19 A 1 1 0 0 3",
        )

    def test_owned_return_and_rows(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
char *describe(int n) {
    char *name=calloc(12,sizeof(char));
    if(!name)return NULL;
    snprintf(name,12,"%04d",n);
    return name;
}
int main(void){
    int **table=calloc(3,sizeof(int *));
    if(!table)return 2;
    for(int i=0;i<3;i++){
        table[i]=malloc(2*sizeof(int));
        if(!table[i])return 3;
        for(int j=0;j<2;j++)table[i][j]=i*10+j;
    }
    int x=table[1][0]+table[2][1];
    char *s=describe(x);
    if(!s)return 4;
    printf("%s %lu",s,strlen(s));
    free(s);
    for(int i=0;i<3;i++)free(table[i]);
    free(table);
    return 0;
}
""",
            expected=b"0031 4",
        )

    def test_static_return(self):
        self.compare(
            r"""
#include <stdio.h>
const char *tag(int x){
    static char name[3]={'a','b',0};
    name[1]=(char)x;
    return name;
}
int main(void) {
    const char *a=tag('c');
    printf("%s ",a);
    const char *b=tag('d');
    printf("%s %s",a,b);
    return 0;
}
""",
            expected=b"ac ad ad",
        )

    def test_limited_string_input(self):
        source = r"""
#include <stdio.h>
int main(void){
    char data[4];
    if(scanf("%s",data)!=1)return 2;
    puts(data);
    return 0;
}
"""
        fixed = self.translate(source)
        self.assertIn("bounded", str(fixed["repairs"]))
        result = subprocess.run(
            [self.compile(fixed)], input=b"toolong\n", capture_output=True, timeout=5
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"does not fit", result.stderr)
        self.translate(source, "--mode", "error", status=1)

    def test_selected_dependency_closure(self):
        source = r"""
extern int unsupported(int);
static int twice(int x) {return 2*x;}
int selected(int x) {return twice(x+1);}
int other(void) {return unsupported(0);}
"""
        self.translate(source, status=1)
        item = self.translate(source, "--function", "selected")
        self.assertIn("selected", item["exports"])
        self.assertNotIn("other", item["exports"])
        binary = self.compile(item, "fn main(){assert_eq!(selected(4),10);}")
        subprocess.run([binary], check=True, timeout=5)
        missing = self.translate(source, "--function", "unknown", status=1)
        self.assertIn("unknown", missing["diagnostic"])

    def test_compact_overflow(self):
        for code, driver, reason in [
            ("int plus(int x){return x+1;}", "plus(i32::MAX)", "signed C overflow"),
            ("int shift(int x,int y){return x<<y;}", "shift(1,32)", "invalid shift"),
        ]:
            item = self.translate(code)
            exe = self.compile(item, "fn main(){let _=" + driver + ";}")
            result = subprocess.run([exe], capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(reason, result.stderr.decode())

    def test_argv_null_terminator(self):
        self.compare(
            r"""
#include <stdio.h>
int main(int argc,char **argv) {
    printf("%d %d %d %d\n",argc, argv[argc] == NULL, !!argv[1], *argv[1]);
    return 0;
}
""",
            args=[""],
            expected=b"2 1 1 0\n",
        )

    def test_borrowed_call_result_is_evaluated_once(self):
        self.compare(
            r"""
#include <stdio.h>
int counter;
int *step(int *p) { ++counter; return p+1; }
int main(void) {
    int v[3]={1,2,3};
    int x=*step(v);
    printf("%d %d\n",x,counter);
    return 0;
}
""",
            expected=b"2 1\n",
        )

    def test_avoid_repeated_side_effects(self):
        for code in [
            "int main(int n,char **v){int i=0;return !!v[i++];}",
            "#include <stdlib.h>\nint *alloc1(void){int *p=calloc(1,4);return p;} int f(void){return !!alloc1();}",
            "#include <stdio.h>\nint f(void){char buf[20];char *p=buf;return !!fgets(p++,8,stdin);}",
        ]:
            with self.subTest(code=code):
                item = self.translate(code, "--frontend", "clang", status=1)
                self.assertEqual(item["status"], "review")
                self.assertNotIn("unsupported syntax tree", item["diagnostic"])

    def test_slice_project_around_foreign_data(self):
        source = r"""
union Message {int code; float number;};
struct Node { struct Node *next; int value; };
struct A {int value;};
struct B {struct A nested; int more;};
static int plus(struct B *p){return p->nested.value+p->more;}
int score(int n){struct B p={{n},3};return plus(&p);}
int foreign(struct Node *p,union Message msg){return msg.code + p->value;}
"""
        self.translate(source, status=1)
        item = self.translate(source, "--function", "score")
        body = (self.out / item["output"]).read_text()
        self.assertNotIn("Node", body)
        self.assertIn("struct A", body)
        self.assertIn("struct B", body)
        exe = self.compile(item, "fn main(){assert_eq!(score(4),7);}")
        subprocess.run([exe], check=True, timeout=5)
        self.translate(source, "--function", "foreign", status=1)

    def test_local_typedef_scope(self):
        self.compare(
            r"""
#include <stdio.h>
typedef unsigned char Count;
int helper(int n) {
    int sum=0;
    { typedef unsigned int Count; Count a=n; sum+=a; }
    Count b=n;
    return sum+b;
}
int main(void) {
    Count n=255;
    int x=helper(300);
    printf("%d %d %lu\n",x,n,sizeof(Count));
    return 0;
}
""",
            expected=b"344 255 1\n",
        )

    def test_vla_length_is_captured(self):
        source = r"""
#include <stdio.h>
long sum(int n){
    int a[n]; long total=0;
    for(int i=0;i<n;i++)a[i]=n+i;
    ++n;
    for(int i=0;i<n-1;i++)total+=a[i];
    return total + sizeof a + sizeof(int[n]);
}
int main(void) {
    int n=3;
    {int n=2; int row[n]; row[0]=4; printf("%lu ",sizeof row);}
    int row[n];
    printf("%ld %lu\n",sum(n),sizeof row);
    return 0;
}
"""
        item = self.compare(source, expected=b"8 40 12\n")
        self.assertIn("variable-length", str(item["repairs"]))
        self.translate(source, "--mode", "error", status=1)

    def test_review_vla_expression(self):
        item = self.translate(
            "int f(int n){int a[n++];return sizeof a;}", "--frontend", "clang", status=1
        )
        self.assertIn("array", item["diagnostic"])

    def test_scalar_initialization_is_explicit(self):
        source = "#include <stdlib.h>\nint f(void){int x;return x;}"
        result = self.translate(source)
        self.assertIn("initialized", str(result["repairs"]))
        self.translate(source, "--mode", "error", status=1)
        self.translate(
            "int f(int v){int x;x=v;return x;}", "--frontend", "clang", "--mode", "error"
        )

    def test_signed_left_shift(self):
        for frontend in ["portable", "clang"]:
            item = self.translate("int f(int n,int s){return n<<s;}", "--frontend", frontend)
            exe = self.compile(item, "fn main(){let _=f(1,31);}")
            result = subprocess.run([exe], capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"signed C shift", result.stderr)

    def test_allocation_diagnostic(self):
        source = r"""
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
int main(void){
    size_t n=SIZE_MAX;
    int *p=calloc(n,sizeof(*p));
    if(!p){perror("allocation");return 2;}
    free(p);
    return 0;
}
"""
        item = self.translate(source)
        self.assertIn("perror", str(item["repairs"]))
        port = subprocess.run([self.compile(item)], capture_output=True, timeout=5)
        self.assertEqual(port.returncode, 2)
        self.assertEqual(port.stderr, b"allocation: Cannot allocate memory\n")
        self.translate(source, "--mode", "error", status=1)
        self.translate('#include <stdio.h>\nvoid f(void){perror("disk");}', status=1)

    def test_lazy_missing_standard_headers(self):
        text = r"""
bool in_range(uint32_t n,const char *text) {
    if (n > INT_MAX || text == NULL) return false;
    return strlen(text) == n;
}
int main(void){
    char *p=calloc(3,1);
    if(!p) return 2;
    p[0]='o'; p[1]='k';
    int ok=in_range(2,p);
    free(p);
    return ok?0:1;
}
"""
        flags = [
            x
            for header in ("stdbool.h", "stdint.h", "limits.h", "string.h", "stdlib.h")
            for x in ("-include", header)
        ]
        item = self.compare(text, cflags=flags)
        self.assertIn("<stdbool.h>", str(item["repairs"]))
        self.assertIn("<string.h>", str(item["repairs"]))
        bad = self.translate(text, "--mode", "error", status=1)
        self.assertIn("bool", bad["diagnostic"])
        unknown = self.translate("int f(void){return unknown_library(1);}", status=1)
        self.assertIn("unknown_library", unknown["diagnostic"])

    def test_inferred_header_is_from_toolchain(self):
        (self.src / "stdbool.h").write_text("#error must not be pulled in implicitly")
        record = self.translate("bool ok(void){return true;}", "--project")
        self.assertEqual(record["exports"], ["ok"])
        self.assertIn("stdbool.h", str(record["repairs"]))
