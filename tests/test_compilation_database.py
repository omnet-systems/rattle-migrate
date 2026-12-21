import json
import subprocess
import sys

from harness import Harness


class CompilationDatabase(Harness):
    def setUp(self):
        super().setUp()
        self.db = self.src / "compile_commands.json"

    def test_per_source_flags_and_scoped_units(self):
        files = {
            "include files/value.h": "#define SCALE 10\n",
            "lib/one.c": '#include "value.h"\nint one(void){return SCALE+VALUE;}',
            "lib/two.c": '#include "value.h"\nint two(void){return SCALE+VALUE;}',
            "app.c": "int one(void); int two(void); int main(void){return one()+two();}",
            "another.c": "#error separate binary",
        }
        entries = [
            {
                "directory": "lib",
                "file": "one.c",
                "arguments": [
                    "this-tool-does-not-exist",
                    "-std=c99",
                    "-DVALUE=1",
                    "-I",
                    "../include files",
                    "-c",
                    "one.c",
                    "-o",
                    "one.o",
                ],
            },
            {
                "directory": str(self.src),
                "file": "lib/two.c",
                "command": 'cc -I"include files" -O2 -DNDEBUG -DVALUE=41 -UVALUE -D VALUE=2 -c lib/two.c',
            },
            {
                "directory": ".",
                "file": "app.c",
                "command": "cc -Wall -MD -MF app.d -c app.c -o app.o",
            },
            {"directory": ".", "file": "unrelated.cpp", "command": "g++ unrelated.cpp"},
        ]
        self.db.write_text(json.dumps(entries))
        item = self.translate(files, "--project", "--compile-commands", self.db)
        self.assertEqual(item["inputs"], ["app.c", "lib/one.c", "lib/two.c"])
        self.assertEqual(subprocess.run([self.compile(item)], timeout=10).returncode, 23)
        report = json.loads((self.out / "report.json").read_text())
        self.assertEqual(report["compilation"]["lib/one.c"]["standard"], "c99")
        self.assertNotIn(str(self.src), json.dumps(report))
        self.assertFalse((self.src / "app.o").exists())
        self.assertFalse((self.src / "app.d").exists())
        selected = self.translate(
            files, "--project", "--compile-commands", self.db, "--unit", "lib/two.c"
        )
        self.assertEqual(selected["exports"], ["two"])

    def test_refuses_unsafe_incomplete_or_ambiguous_entries(self):
        (self.src / "good.c").write_text("int good(void){return 1;}")
        (self.src / "other.c").write_text("int other(void){return 2;}")
        sentry = self.root / "executed"
        base = {"directory": ".", "file": "good.c", "command": "cc -c good.c"}
        out = self.root / "out"
        for data, flags in [
            ([], []),
            ([base, base], []),
            ([base], ["--unit", "other.c"]),
            ([{**base, "directory": None}], []),
            ([{**base, "arguments": ["cc", 3]}], []),
            ([{**base, "command": "cc -c good.c -isystem /tmp"}], []),
            ([{**base, "command": "cc -Xclang -load -Xclang bad.so good.c"}], []),
            ([{**base, "command": "cc -include /tmp/a.h good.c"}], []),
            ([{**base, "command": "cc @response good.c"}], []),
            ([{**base, "command": f"cc -c good.c && touch {sentry}"}], []),
            ([{**base, "command": "cc -std=c++20 good.c"}], []),
        ]:
            with self.subTest(data=data, flags=flags):
                self.db.write_text(json.dumps(data))
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "rattle_migrate",
                        self.src,
                        out,
                        "--project",
                        "--compile-commands",
                        self.db,
                        *flags,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse(out.exists())
                self.assertFalse(sentry.exists())

    def test_explicit_header_for_host_provided_records(self):
        header = self.src / "api.h"
        header.write_text("struct List {int value; struct List *next;};")
        source = "int read_head(struct List *h){return h ? h->value : -1;}"
        result = self.translate(source, "--project", "--include", "api.h", "--mode", "error")
        agent = json.loads((self.out / "report.json").read_text())
        self.assertEqual(agent["preprocessor"]["headers"], ["api.h"])
        binary = self.compile(
            result,
            """
fn main(){
    let mut state = CState::new();
    let head = state.c_nodes_List.insert(List { value: 9, next: CNodeId(0) });
    assert_eq!(read_head(head, &mut state),9);
    assert_eq!(read_head(None, &mut state),-1);
}
""",
        )
        subprocess.run([binary], check=True, timeout=5)

    def test_explicit_header_must_be_inside_root(self):
        (self.src / "main.c").write_text("int main(void){return 0;}")
        (self.root / "outside.h").write_text("#define SECRET 10")
        (self.src / "alias.h").symlink_to(self.root / "outside.h")
        for name in ("../outside.h", "missing.h", "alias.h", "main.c"):
            out = self.root / "out"
            r = subprocess.run(
                [sys.executable, "-m", "rattle_migrate", self.src, out, "--include", name],
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertFalse(out.exists())
