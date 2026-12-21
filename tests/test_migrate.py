import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rattle_migrate import c


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src = self.base / "in"
        self.src.mkdir()
        self.out = self.base / "out"

    def run_cli(self, status):
        result = subprocess.run(
            [sys.executable, "-m", "rattle_migrate", self.src, self.out],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return json.loads((self.out / "report.json").read_text())

    def test_nested_units(self):
        for directory in ("a", "b"):
            folder = self.src / directory
            folder.mkdir()
            (folder / "f.c").write_text("int f(void){return 1;}")
        (self.src / "api.h").write_text("int f(void);")
        (self.src / ".hidden.c").write_text("bad C")
        files = self.run_cli(0)["files"]
        self.assertEqual([i["source"] for i in files], ["a/f.c", "api.h", "b/f.c"])
        self.assertEqual(files[1]["status"], "declarations")
        self.assertNotEqual(files[0]["output"], files[2]["output"])
        self.run_cli(2)

    def test_review(self):
        (self.src / "good.c").write_text("int f(){return 0;}")
        (self.src / "bad.c").write_text("/* one\ntwo */\n#error broken configuration")
        (self.src / "link.c").symlink_to(self.src / "good.c")
        (self.src / "broken.c").write_bytes(b"\xff")
        files = self.run_cli(1)["files"]
        self.assertEqual([i["status"] for i in files], ["review", "review", "translated", "review"])
        self.assertIn(":3:", files[0]["diagnostic"])
        self.assertIn("broken configuration", files[0]["diagnostic"])
        self.assertNotIn(str(self.base), json.dumps(files))

    def test_macro_header(self):
        (self.src / "config.h").write_text("#define X 10")
        files = self.run_cli(1)["files"]
        self.assertEqual(files[0]["status"], "declarations")

    def test_rejected(self):
        for text in [
            '#include "other.h"',
            "int f(",
            "int f(){goto a; a:return 1;}",
            "int f(){return unknown();}",
            "int x;",
            "int f(int *p){return p[2];}",
            'int f(){printf("%s", 5);return 1;}',
            "int f(){int a=1;return a++;}",
        ]:
            with self.subTest(text=text), self.assertRaises(c.Rejected):
                c.translate(text)

    def test_program(self):
        source = self.src / "demo.c"
        source.write_text(r"""
#include <stdint.h>
#include <stdio.h>
int fib(int n) {return n < 2 ? n : fib(n-1)+fib(n-2);}
int main(void) {
    uint8_t n=255;
    unsigned x=0xffffffffU;
    int sum=0;
    for(int i=0;i<10;i++){
        if (i%2==0) continue;
        sum+=i;
    }
    while(n>250) n--;
    int type=3;
    puts("/*hello*/ {test}");
    printf("%d %u %d %d %d %d %%\n",fib(10),x+1,n+n,sum,type, 0 && 4/type);
    return 7;
}
""")
        record = self.run_cli(0)["files"][0]
        rt = self.out / record["output"]
        self.assertEqual(rt.name, "main.rt")
        code = rt.read_text().split("\n", 1)
        self.assertEqual(code[0], "#![dialect(Rust)]")
        subprocess.run(["cc", "-std=c11", source, "-o", self.base / "oracle"], check=True)
        subprocess.run(
            [
                "rustc",
                "--edition",
                "2021",
                "-Aunused",
                "-",
                "-o",
                self.base / "candidate",
            ],
            input=code[1],
            text=True,
            check=True,
        )
        for binary in ("oracle", "candidate"):
            result = subprocess.run([self.base / binary], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 7)
            self.assertEqual(result.stdout, b"/*hello*/ {test}\n55 0 500 25 3 0 %\n")

    def test_skill(self):
        skill = Path("skills/rattle-port/SKILL.md").read_text()
        code = skill.split("```rust\n#![dialect(Rust)]\n")[1].split("```")[0]
        code += "fn main(){assert_eq!([scaled_sum(&[]),scaled_sum(&[0]),scaled_sum(&[255]),scaled_sum(&[255;200])],[0,1,511,36664]);}"
        binary = self.base / "skill"
        subprocess.run(["rustc", "-", "-o", binary], input=code, text=True, check=True)
        subprocess.run([binary], check=True)
