import subprocess

from harness import Harness

PRELUDE = r"""
#include <stdlib.h>
#include <stdio.h>
typedef struct Node Node;
struct Node { int value; Node *next; };
Node *push(Node *head, int x) {
    Node *n=malloc(sizeof *n);
    if(!n)return NULL;
    n->value=x;
    n->next=head;
    return n;
}
int sum(const Node *n){
    int s=0;
    while(n){s+=n->value; n=n->next;}
    return s;
}
void release(Node *head) {
    while(head){Node *next=head->next; free(head); head=next;}
}
"""


class NodeStorage(Harness):
    def test_list(self):
        item = self.compare(
            PRELUDE
            + r"""
int main(void){
    Node *head=NULL;
    for(int i=0;i<20;i++){
        head=push(head,i);
        if(!head)return 2;
    }
    Node *saved=head->next;
    head->next=head->next->next;
    saved->value=99;
    printf("%d %d %d %zu\n",sum(head),saved->value,head->next==saved->next,sizeof(Node));
    free(saved);
    release(head);
    return 0;
}
""",
            expected=b"172 99 1 16\n",
        )
        self.assertIn("node", str(item["warnings"]).lower())

    def test_table(self):
        self.compare(
            PRELUDE
            + r"""
int main(void) {
    Node **list=calloc(4,sizeof *list);
    if(!list)return 2;
    for(int i=0;i<32;i++){
        list[i%4]=push(list[i%4],i);
    }
    for(int i=0;i<4;i++){
        printf("%d\n",sum(list[i]));
        release(list[i]);
    }
    free(list);
    return 0;
}
""",
            expected=b"112\n120\n128\n136\n",
        )

    def test_stale_id(self):
        # The source access is undefined. Run only the generated program.
        item = self.translate(
            PRELUDE
            + r"""
int main(void){
    Node *a=push(NULL,12);
    Node *b=a;
    free(a);
    Node *fresh=push(NULL,51);
    if(!fresh)return 3;
    return b->value;
}
"""
        )
        result = subprocess.run([self.compile(item)], capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"released C node", result.stderr)

    def test_ambiguous_graph_layout(self):
        for body in [
            "Node *f(void){Node x={0};return &x;}",
            "Node *f(void){Node *a=malloc(4*sizeof(Node));return a;}",
            "int f(Node *n){return n[3].value;}",
            "int f(Node *a,Node *b){return a<b;}",
        ]:
            with self.subTest(body=body):
                self.translate(PRELUDE + body, status=1)

    def test_record_holds_links_to_a_separate_pool(self):
        self.compare(
            PRELUDE
            + r"""
struct List {Node *head,*tail;};
struct Path {struct Path *next; Node *node;};
int value(struct List *q){return q->head->value + q->tail->value;}
int main(void) {
    struct List q;
    q.head=push(NULL,5);
    q.tail=push(q.head,12);
    struct Path *p=calloc(1,sizeof *p);
    if(!p || !q.head || !q.tail)return 1;
    p->node=q.tail;
    p->node->value++;
    printf("%d %d\n",value(&q),p->node->next==q.head);
    free(p);
    release(q.tail);
    return 0;
}
""",
            expected=b"18 1\n",
        )

    def test_distinct_node_pools_are_not_interchangeable(self):
        self.translate(
            PRELUDE
            + r"""
struct Path {struct Path *next; Node *node;};
void bad(struct Path *p){p->node=(Node *)p;}
""",
            status=1,
        )
