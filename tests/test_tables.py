import subprocess

from harness import Harness


class TableCursors(Harness):
    def test_row_is_captured_once_and_keeps_its_prefix(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
int main(void){
    int **m=calloc(3,sizeof *m);
    if(!m)return 1;
    for(int j=0;j<2;j++){
        m[j]=calloc(3,sizeof **m);
        if(!m[j])return 2;
        m[j][1]=7+j;
    }
    int i=0;
    int *p=m[i++];
    ++p;
    p[-1]=p[0]+10;
    printf("%d %d %d %d\n",i,p[0],m[0][0],m[1][0]);
    int *absent=m[2];
    printf("%d\n",absent==NULL);
    free(m[0]);free(m[1]);free(m);
    return 0;
}
""",
            expected=b"1 7 17 0\n1\n",
        )

    def test_borrowed_row_bounds(self):
        item = self.translate("int pick(int **a,int r,int c){int *p=a[r];return p[c];}")
        binary = self.compile(item, "fn main(){pick(&mut [Some(vec![7])],0,1);}")
        result = subprocess.run([binary], timeout=5, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"out of bounds", result.stderr)

    def test_row_cannot_silently_follow_replacement(self):
        self.translate(
            """#include <stdlib.h>
            int pick(int **a){int *p=a[0];a[0]=calloc(1,sizeof(int));return p[0];}""",
            status=1,
        )

    def test_row_cannot_change_element_type_through_cast(self):
        self.translate("int pick(int **a){short *p=(short*)a[0];return p[0];}", status=1)


class VariableArrays(Harness):
    def test_bound_arithmetic_uses_declaration_time_values(self):
        self.compare(
            r"""
#include <stdio.h>
int f(int n,short k){
    int a[n+k], b[n*2];
    a[n+k-1]=5;b[n*2-1]=7;
    ++n; ++k;
    return sizeof a + sizeof b + a[n+k-3] + b[n*2-3];
}
int main(void){printf("%d\n", f(3,2));return 0;}
""",
            expected=b"56\n",
        )

    def test_matrix_updates_and_sizes(self):
        self.compare(
            r"""
#include <stdio.h>
int f(int n,int *cols){
    int m[n][*cols];
    for(int i=0;i<n;i++)
        for(int j=0;j<*cols;j++)m[i][j]=i*10+j;
    m[1][2]+=m[0][1];
    ++n; ++*cols;
    return sizeof m + sizeof m[0] + m[1][2];
}
int main(void){int w=3;printf("%d\n",f(2,&w));return 0;}
""",
            expected=b"49\n",
        )

    def test_invalid_bound_never_becomes_a_large_allocation(self):
        item = self.translate("int f(int n){int m[n][n-1];return sizeof m;}")
        binary = self.compile(item, "fn main(){f(1);}")
        result = subprocess.run([binary], timeout=5, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"zero C array bound", result.stderr)

    def test_no_side_effect_or_unresolved_bound(self):
        for dim in ("n++", "n + k++", "f(n)", "++n"):
            with self.subTest(dim=dim):
                self.translate(
                    f"int f(int n);int g(int n,int k){{int m[n][{dim}];return sizeof m;}}",
                    status=1,
                )


class OwnedResults(Harness):
    def test_row_table_return_preserves_allocations_and_null_entries(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
int **build(int n) {
    int **out=calloc(n,sizeof *out);
    if(!out)return NULL;
    for(int i=0;i<n-1;i++){
        out[i]=calloc(i+1,sizeof **out);
        if(!out[i])return NULL;
        out[i][i]=i+10;
    }
    return out;
}
int main(void){
    int **table=build(3);
    if(!table)return 1;
    printf("%d %d %d\n",table[0][0],table[1][1],table[2]==NULL);
    for(int i=0;i<3;i++)free(table[i]);
    free(table);
    return 0;
}
""",
            expected=b"10 11 1\n",
        )

    def test_row_output_slot(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
void lengths(int **out,int n) {
    *out=calloc(n,sizeof(int));
    if(!*out)return;
    for(int i=0;i<n;i++)(*out)[i]=i+2;
}
int main(void) {
    int **slots=calloc(1,sizeof *slots);
    if(!slots)return 1;
    lengths(slots,3);
    if(!slots[0])return 2;
    printf("%d %d\n",slots[0][0],slots[0][2]);
    free(slots[0]);free(slots);
    return 0;
}
""",
            expected=b"2 4\n",
        )

    def test_temporary_record_result_evaluated_once(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
struct Pair {int first,second;};
struct Pair *make(int a) {
    struct Pair *p=calloc(1,sizeof *p);
    if(!p)return NULL;
    p->first=a;p->second=a+1;
    return p;
}
int main(void) {
    int i=7;
    int next=make(i++)->second;
    printf("%d %d\n",i,next);
    return 0;
}
""",
            expected=b"8 8\n",
        )

    def test_no_implicit_transfer_of_borrowed_row(self):
        self.translate("void f(int **out,int *row){*out=row;}", status=1)

    def test_no_temporary_record_escape(self):
        self.translate(
            """#include <stdlib.h>
            struct T {int n;};
            struct T *make(void){struct T *p=calloc(1,sizeof *p);return p;}
            int *bad(void){return &make()->n;}""",
            status=1,
        )


class OwnershipTransfer(Harness):
    def test_successive_allocations_move_into_persistent_owner(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
int main(void) {
    int *current=calloc(2,sizeof *current);
    if(!current)return 1;
    for(int i=0;i<5;i++){
        int *next=calloc(2,sizeof *next);
        if(!next)return 2;
        next[0]=current[0]+i;
        next[1]=current[1]+next[0];
        free(current);
        current=next;
    }
    printf("%d %d\n",current[0],current[1]);
    free(current);
    return 0;
}
""",
            expected=b"10 20\n",
        )

    def test_outstanding_alias_prevents_loop_transfer(self):
        self.translate(
            """#include <stdlib.h>
            int f(void){
                int *a=calloc(1,sizeof *a), *old=a;
                a=NULL;
                for(int i=0;i<2;i++){
                    int *b=calloc(1,sizeof *b);
                    free(a); a=b;
                }
                return *old;
            }""",
            status=1,
        )


class MixedReturn(Harness):
    def test_distinguish_borrowed_and_owned_results(self):
        source = r"""
#include <stdlib.h>
int *pick(int *values,int *length,int which) {
    if(which==0)return NULL;
    if(which==1){values[0]++;*length=1;return values;}
    int *out=calloc(2,sizeof *out);
    if(!out)return NULL;
    *length=2;out[0]=values[0]+which;out[1]=42;
    return out;
}
"""
        item = self.translate(source)
        self.assertIn("values", str(item["warnings"]))
        exe = self.compile(
            item,
            """
fn main(){
    for branch in 0..3{
        let mut values=[7]; let mut size=[0];
        let result=pick(&mut values,&mut size,branch);
        match result {
            None => println!("none"),
            Some(CBufferResult::Borrowed(pos)) => println!("borrow {} {}", values[pos], size[0]),
            Some(CBufferResult::Owned(a)) => println!("own {} {} {}",a[0],a[1],size[0]),
        }
    }
}
""",
        )
        reference = self.root / "ref"
        subprocess.run(
            ["cc", "-std=c11", "-x", "c", "-", "-o", reference],
            input=source
            + r"""
#include <stdio.h>
int main(void){
    for(int i=0;i<3;i++){
        int values[]={7}, n=0;
        int *result=pick(values,&n,i);
        if(!result)puts("none");
        else if(result==values)printf("borrow %d %d\n",result[0],n);
        else {printf("own %d %d %d\n",result[0],result[1],n);free(result);}
    }
}
""",
            text=True,
            check=True,
            timeout=10,
        )
        expected = subprocess.check_output([reference], timeout=5)
        self.assertEqual(expected, b"none\nborrow 8 1\nown 9 42 2\n")
        self.assertEqual(subprocess.check_output([exe], timeout=5), expected)

    def test_ambiguous_or_escaping_source_remains_review(self):
        for branch in ("if(x)return a;if(y)return b;", "int tmp=1;if(x)return &tmp;"):
            self.translate(
                "#include <stdlib.h>\nint *f(int *a,int *b,int x,int y){"
                + branch
                + "int *p=calloc(1,sizeof(int));return p;}",
                status=1,
            )


class Destructors(Harness):
    def test_free_moves_the_owner_and_accepts_a_null_value(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
void consume(int *p) {
    if(p)printf("%d\n",*p);
    free(p);
}
int main(void) {
    int *p=calloc(1,sizeof *p);
    if(!p)return 1;
    *p=42;
    consume(p);
    consume(NULL);
    return 0;
}
""",
            expected=b"42\n",
        )

    def test_cannot_consume_borrow_or_use_moved_value(self):
        for body in (
            "int a[2];consume(a);return 0;",
            "int *p=calloc(2,sizeof *p);consume(p);return p[0];",
            "int *p=calloc(2,sizeof *p);consume(p+1);return 0;",
        ):
            self.translate(
                "#include <stdlib.h>\nvoid consume(int *p){free(p);}int f(void){" + body + "}",
                status=1,
            )


class RecursiveRows(Harness):
    def test_row_selection_evaluates_once_and_spans_recursive_call(self):
        self.compare(
            r"""
#include <stdlib.h>
#include <stdio.h>
int choose(int *n){int z=*n;*n=z+1;return z%2;}
int rec(int **m,int d){
    if(!d)return 0;
    int *row=m[d%2];
    row[0]+=d;
    int sum=rec(m,d-1);
    return sum + row[0];
}
int main(void){
    int **t=calloc(2,sizeof *t);
    if(!t)return 1;
    for(int i=0;i<2;i++){t[i]=calloc(2,sizeof **t);if(!t[i])return 1;}
    int n=0;
    t[choose(&n)][0]=11;
    t[choose(&n)][0]=12;
    int result=rec(t,3);
    printf("%d %d %d %d\n",n,t[0][0],t[1][0],result);
    free(t[0]);free(t[1]);free(t);return 0;
}
""",
            expected=b"2 13 16 45\n",
        )

    def test_recursive_row_replacement_requires_review(self):
        self.translate(
            """#include <stdlib.h>
            int f(int **m,int n) {
                if(n==0){m[0]=calloc(1,sizeof **m);return 0;}
                int *p=m[0]; int v=f(m,n-1); return p[0]+v;
            }""",
            status=1,
        )
