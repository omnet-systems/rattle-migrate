from harness import Harness


class ForwardCalls(Harness):
    def test_forward_call_checks_later_definition(self):
        source = r"""
#include <stdio.h>
int total(int *a,int count){
    return count ? a[0]+rest(a+1,count-1) : 0;
}
int rest(int *a,int count){return total(a,count);}
int main(void){int a[]={3,5,9};printf("%d\n",total(a,3));return 0;}
"""
        # Supply the missing prototype only to the C reference.
        (self.src / "prototype.h").write_text("int rest(int *,int);\n")
        item = self.compare(
            source,
            "--frontend",
            "clang",
            cflags=("-include", self.src / "prototype.h"),
            expected=b"17\n",
        )
        self.assertIn("rest", str(item["repairs"]))
        self.translate(source, "--mode", "error", status=1)

    def test_never_invent_an_external_or_conflicting_definition(self):
        for definition in [
            "",
            "int g(int *p){return p[0];}",
            "int g(int n,int k){return n+k;}",
            "double g(int n){return n;}",
        ]:
            with self.subTest(definition=definition):
                self.translate(
                    "int f(int n){return g(n);}" + definition, "--frontend", "clang", status=1
                )

    def test_documented_node_contract_is_explicit_and_local(self):
        source = r"""/**
 * Definition for the host's chain.
 * struct Link {
 *     int num;
 *     struct Link *after;
 * };
 */
#include <stdio.h>
#include <stdlib.h>
int sum(struct Link *p){int s=0;while(p){s+=p->num;p=p->after;}return s;}
int main(void){
    struct Link *a=calloc(1,sizeof *a);
    if(!a)return 2;
    a->num=17;
    printf("%d\n",sum(a));free(a);
    return 0;
}
"""
        contract = self.src / "host.inc"
        contract.write_text("struct Link { int num; struct Link *after; };\n")
        item = self.compare(source, cflags=("-include", contract), expected=b"17\n")
        self.assertIn("struct Link", str(item["repairs"]))
        self.translate(source, "--mode", "error", status=1)
        self.translate(source, "--project", status=1)
        self.translate(source, "--include", "host.inc", "--mode", "error")

    def test_never_interpret_arbitrary_comment_content(self):
        comment = "/**\n * Definition for a sample.\n * struct X {\n * int n;\n * struct X *next;\n * };\n */"
        for prefix in (
            "",
            comment.replace("Definition for", "Old version of"),
            comment.replace("int n;", 'int n;\n * #include "other.h"'),
            comment.replace("struct X *next;", "void (*callback)(void);"),
            comment.replace("int n;", "int other;"),
            comment.replace("struct X *next;", "struct Y *next;"),
        ):
            with self.subTest(prefix=prefix):
                self.translate(prefix + "\nint f(struct X *s){return s->n;}", status=1)

    def test_legacy_integer_declaration_reported(self):
        source = r"""
#include <stdio.h>
int bigger(a,b){return a>b?a:b;}
int main(void){auto i=5;printf("%d\n",bigger(i,3)); return 0;}
"""
        item = self.compare(source, "--frontend", "clang", cflags=("-std=gnu89",), expected=b"5\n")
        self.assertIn("implicit-int", str(item["repairs"]))
        self.translate(source, "--mode", "error", status=1)

    def test_gnu_uint_requires_a_real_header(self):
        source = r"""
#include <stdio.h>
int main(void){uint n=12;printf("%u\n",n);return 0;}
"""
        item = self.compare(
            source, cflags=("-std=gnu11", "-include", "sys/types.h"), expected=b"12\n"
        )
        self.assertIn("sys/types.h", str(item["repairs"]))
        self.translate(source, "--std", "c11", status=1)

    def test_recovered_headers_have_one_portable_diagnostic(self):
        source = r"""
#include <stdio.h>
int main(void){
    bool ok=INT_MAX>255;
    printf("%d\n",ok);
    return 0;
}
"""
        item = self.compare(
            source,
            "--frontend",
            "clang",
            cflags=("-include", "stdbool.h", "-include", "limits.h"),
            expected=b"1\n",
        )
        self.assertEqual(
            item["repairs"],
            ["demo.c: supplied missing standard declarations from <limits.h>, <stdbool.h>"],
        )

    def test_inference_must_not_read_an_include_directory_override(self):
        header = "custom/stdbool.h"
        item = self.translate(
            {"demo.c": "bool ok(void){return true;}", header: "#error never use implicitly\n"},
            "--project",
            "-I",
            "custom",
            status=1,
        )
        self.assertIn("shadows", item["diagnostic"])
        self.assertNotIn("never use", item["diagnostic"])

    def test_legacy_standalone_code_can_have_a_host_header(self):
        fixture = self.src / "provided.inc"
        fixture.write_text("#define BASE 31\n")
        code = r"""
#include <stdio.h>
int value(n){return BASE+n;}
int main(void){printf("%d\n",value(9));return 0;}
"""
        item = self.compare(
            code,
            "--include",
            "provided.inc",
            expected=b"40\n",
            cflags=("-std=gnu89", "-include", fixture),
        )
        self.assertIn("implicit-int", str(item["repairs"]))
        for options in (("--mode", "error"), ("--project",), ("--std", "c11")):
            self.translate(code, "--include", "provided.inc", *options, status=1)
