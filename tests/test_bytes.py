import subprocess

from harness import Harness

READ = r"""
int first(const void *src){
    const unsigned char *data=src;
    if(!src)return -1;
    return data[0];
}
int through(const void *p){return first(p);}
"""


class ByteBuffer(Harness):
    def test_void_storage_as_unsigned_bytes(self):
        self.compare(
            READ
            + r"""
#include <stdio.h>
void store(void *dest,unsigned char n){
    unsigned char *cursor=dest;
    if(!dest)return;
    *cursor++=n;*cursor=n+1;
}
int main(void){
    unsigned char a[3]={1,2,3};
    store(a+1,255);
    printf("%d %d %d\n",through(a+1),through(NULL),a[2]);
    return 0;
}
""",
            expected=b"255 -1 0\n",
        )

    def test_indirect_null_and_empty_slice_are_distinct(self):
        item = self.translate(READ)
        exe = self.compile(
            item,
            "fn main(){assert_eq!(through(None),-1); through(Some(&[]));}",
        )
        result = subprocess.run([exe], capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"out of bounds", result.stderr)

    def test_no_reinterpretation_of_wider_elements_or_writable_const(self):
        for text in (
            "int f(const void *x){return *(const int*)x;}",
            "void f(const void *x){*(unsigned char*)x=3;}",
        ):
            self.translate(text, status=1)

    def test_literal_through_wrappers(self):
        self.compare(
            r"""
#include <stdio.h>
int get(char *s){return s[1];}
int twice(char *s,char *other){return get(s)+other[0];}
int main(void){char *s="abc";printf("%d\n",twice(s,s));return 0;}
""",
            expected=b"195\n",
        )

    def test_distinct_readers_can_share_table_rows(self):
        self.compare(
            r"""
#include <stdio.h>
#include <stdlib.h>
int score(char *a,char *b){return a[0]*10 + b[0];}
int main(void){
    char **rows=calloc(2,sizeof *rows);
    if(!rows)return 1;
    for(int i=0;i<2;i++){
        rows[i]=calloc(1,1);
        if(!rows[i])return 2;
        rows[i][0]=i+3;
    }
    for(int j=0;j<2;j++)printf("%d ",score(rows[0],rows[j]));
    free(rows[0]);free(rows[1]);free(rows);return 0;
}
""",
            expected=b"33 34 ",
        )

    def test_literal_never_acquires_a_mutable_borrow(self):
        self.translate(
            'void mutate(char *s){s[0]=5;} void caller(void){char *p="text";mutate(p);}',
            status=1,
        )
