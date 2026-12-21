from harness import Harness


class IndirectCursors(Harness):
    def test_mutating_two_positions_in_a_single_buffer(self):
        self.compare(
            r"""
#include <stdio.h>
static void copy(char **dst,char **src){
    while((*src)[0] && (*src)[0]!='!'){
        (*dst)[0]=(*src)[0];
        ++*src;
        *dst+=1;
    }
}
static void advance(char **src){(*src)++;}
int main(void){
    char line[]="_ab!cd!";
    char *in=line,*out=line;
    advance(&in);
    copy(&out,&in);
    advance(&in);
    copy((char**)&out,&in);
    *out=0;
    printf("%s %ld %ld\n",line,in-line,out-line);
    return 0;
}
""",
            "--function",
            "main",
            expected=b"abcd 6 4\n",
        )

    def test_no_aliasing_of_the_cursor_variable_itself(self):
        self.translate(
            """static void next(char **a,char **b){++*a; ++*b;}
            int main(void){char buf[3]={0};char *p=buf;next(&p,&p);return 0;}""",
            "--function",
            "main",
            status=1,
        )

    def test_cannot_replace_a_borrowed_cursor_with_an_unrelated_pointer(self):
        self.translate(
            """static void replace(char **p,char *q){*p=q;}
            int main(void){char a[3]={0}, b[3]={0};char *p=a;replace(&p,b);return *p;}""",
            "--function",
            "main",
            status=1,
        )

    def test_distinct_arguments_compare_elements_not_values(self):
        self.compare(
            r"""
#include <stdio.h>
int same(const int *a,const int *b){return a==b;}
void exchange(int *a,int *b){
    if(a==b)return;
    int tmp=*a;*a=*b;*b=tmp;
}
int main(void){
    int a[]={4,9},b[]={4,7};
    printf("%d %d %d %d\n",same(a,a),same(a,b),same(NULL,NULL),same(a,NULL));
    exchange(a,a);
    exchange(a,a+1);
    printf("%d %d\n",a[0],a[1]);
    return 0;
}
""",
            expected=b"1 0 1 0\n9 4\n",
        )

    def test_ordering_unrelated_arguments_needs_review(self):
        self.translate("int cmp(int *a,int *b){return a<b;}", status=1)
