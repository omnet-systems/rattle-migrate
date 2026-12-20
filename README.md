# Rattle Migrate

Translate a directory of C source files into the [Rust dialect of Rattle](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/tests/dialect). The first release targets standalone integer functions and small programs on x86-64 Linux. It emits readable `.rt` sources and a JSON report for cases that need human or agent review.

[Original C decoder](examples/utf8/input/utf8.h) → [generated Rattle](examples/utf8/generated/units/utf8.h/src/lib.rt) · [Porting skill](skills/rattle-port/SKILL.md) · [HTTP starter](https://github.com/omnet-systems/rattle-http)

## Try it

From this checkout with Python 3.10 or later, a C compiler and Rust installed, run

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
rattle-migrate examples/utf8/input out
cat out/report.json
scripts/compare
```

The comparison regenerates the decoder, checks the committed output byte for byte and runs 65,536 inputs through C and the generated code. This quick path uses rustc after removing the Rattle dialect line. The [example notes](examples/utf8/README.md) describe the contract, input coverage and native build.

For your own project, use `rattle-migrate path/to/input fresh-output`. The destination must be new and outside the source tree. Hidden paths are ignored. The translator reads text without invoking the preprocessor or running project scripts.

| Status in report.json | Meaning |
| --- | --- |
| translated | One independent crate under units/<relative file>/src, with main.rt for an integer entry point or lib.rt for functions |
| declarations | Only declarations or empty input, no executable code emitted |
| review | Translation stopped for that file. The diagnostic explains the first obstacle. Other units still run. |

Exit 0 means at least one unit translated and none require review. Exit 1 means review or no translated units. Exit 2 means invalid arguments or a filesystem error. Translation success alone makes no claim about compilation or behavior.

## What translates

- Integer arithmetic, fixed-width types, comparisons, short-circuit logic, casts, shifts, conditional expressions, unsigned wrapping, scalar calls and recursion.
- Branches, while and for loops, break, continue, assignment, standalone increments, inferred-size const lookup tables and selected pointer patterns.
- Literal puts and printf statements with %d, %i, %u, %x and %%. A zero-argument int main gets an exit-status wrapper.
- Simple header guards and stdint.h, stddef.h and stdio.h includes. Each file must stand alone.

The target uses signed char and 64-bit long and size_t. A byte pointer becomes a read-only slice. Other scalar pointers become references to single values. Mutable references require disjoint storage. Suffix returns borrow their input. Callers must supply valid lengths, non-null references and in-bounds offsets. These signatures change the ABI. Review every pointer conversion and any reliance on implementation-defined behavior.

This release has no cross-file linking, general macro expansion, struct layout translation, general pointer arithmetic, floating-point lowering or formal equivalence proofs. Preserve source license notices alongside generated files. Only build trusted and reviewed code. [Upstream](https://github.com/anthropics/rattle) describes Rattle as an unaudited research preview and warns against deployment.

## Resolve a rejected file

Give an agent [the skill](skills/rattle-port/SKILL.md), the input and the report. For Codex, copy the `skills/rattle-port` folder to `.agents/skills/` in a working project and invoke `$rattle-port`. Keep hand ports separate from generated output.

## Extend and test

```sh
python -m unittest discover -s tests -v
scripts/compare rustc
```

The [driver](rattle_migrate/cli.py) owns traversal, output layout and diagnostics. A frontend declares language, extensions, a Rejected exception and translate(text). Return a dialect body without the attribute, return empty text for declarations or raise Rejected with a source location. Register the module in FRONTENDS and add positive, negative and executable differential tests. C++ and Rust are future frontends. See [design and field tests](DESIGN.md).

[MIT](LICENSE) · [OMNET Systems](https://github.com/omnet-systems)
