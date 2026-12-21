# Rattle Migrate

**Turn C into checked Rattle source, one function or one project at a time.** The CLI generates `.rt` files in [Rattle’s Rust dialect](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/tests/dialect), a JSON review report and optional Bazel targets. It keeps the original C intact.

[Coverage and performance](benchmarks/README.md) · [Codex and Claude skill](skills/rattle-port/SKILL.md) · [Real C examples](#examples) · [Translation design](DESIGN.md)

For example, this C function reads a word at a caller-supplied index.

```c
#include <stdint.h>
uint32_t peek(const uint32_t *data, unsigned i) {
    return data[i];
}
```

The generated interface takes a slice that carries its length. An out-of-bounds read stops the program.

```rust
#![dialect(Rust)]

pub fn peek(data: &[u32], i: u32) -> u32 {
    return data[i as usize];
}
```

A `translated` result passed Rust type and borrow checking with unsafe code forbidden. Run the native proof build and compare behavior against C before relying on a port. This independent experimental project targets **C input on x86-64 Linux**.

On the [pinned standalone routines](benchmarks/README.md), 121 of 151 files translated and passed native proof builds. Of those, 92 needed reported repairs. Strict mode translated 29, or 95 with the host's declarations supplied. See the [differential tests](#examples) for the smaller set actually executed against C.

## Ask Codex or Claude Code

Paste this into an agent with access to your project. Replace `src/` with the smallest directory containing your program and its headers.

> Use https://github.com/omnet-systems/rattle-migrate and follow skills/rattle-port/SKILL.md. Run the doctor, then migrate src/ as one C project into a fresh sibling directory using --project --bazel --json. Reuse compile_commands.json if available. Use --verify if a trusted native toolchain is ready. Keep the original C untouched. Report repairs and unresolved files. Compare the port with our tests on defined inputs. Tell me whether native verification ran and what remains to review.

The checkout exposes the same skill to [Codex](https://developers.openai.com/codex/skills/) and [Claude Code](https://code.claude.com/docs/en/skills). Invoke `$rattle-port` in Codex or `/rattle-port` in Claude Code. To add the skill to another project, install the CLI below and run the matching command. An existing edited skill is left intact.

```sh
rattle-migrate --install-skill codex path/to/project
rattle-migrate --install-skill claude path/to/project
```

## Try it

Use Python 3.10+, Linux development headers for glibc, Rust with `rustc` and preferably `rustfmt`. Install Clang or use the `[clang]` extra, which pins the tested Zig 0.15.2 fallback. The CLI prefers a working local Clang. You need a C compiler for the comparisons. The Rattle toolchain is needed only for native builds and proofs. Native execution targets x86-64-v3 Linux. Run the commands from a trusted environment.

With [uv](https://docs.astral.sh/uv/), run the CLI from GitHub without a permanent install.

```sh
uvx --from 'rattle-migrate[clang] @ git+https://github.com/omnet-systems/rattle-migrate.git' rattle-migrate --doctor
uvx --from 'rattle-migrate[clang] @ git+https://github.com/omnet-systems/rattle-migrate.git' rattle-migrate src/ ../my-port --project --bazel --json
```

Or clone the repository to try the examples and keep the tool installed locally.

```sh
git clone https://github.com/omnet-systems/rattle-migrate.git
cd rattle-migrate
python3 -m venv .venv
. .venv/bin/activate
python -m pip install '.[clang]'
rattle-migrate --doctor
rattle-migrate examples/sensors/input build/my-port --project --mode error --bazel --json
scripts/compare-sensors
```

The sensor example combines three C files. Open `build/my-port/units/project/src/main.rt` and `build/my-port/report.json`. The comparison command independently regenerates the port and checks the output of all three sensor batches against C.

## Choose the scope

Every invocation needs a **new output directory outside the input tree**. Hidden files and directories are skipped. Symlinks are never followed as project headers. The tool does not run the input project's build system or its programs.

```sh
# Translate a library header using its public configuration.
rattle-migrate examples/jsmn/input/jsmn.h build/json -DJSMN_PARENT_LINKS

# Migrate just the callback-based reader and its helpers.
rattle-migrate examples/inih/input build/ini --project --function ini_parse_stream

# Translate independent units and keep working after a file needs review.
rattle-migrate examples/utf8/input build/decoder --mode error --json

# Supply include paths relative to the input and the project's real macro choices.
rattle-migrate path/to/project build/port --project --unit src/lib.c --unit src/app.c -Iinclude -DFEATURE=1 -UDEBUG --std c11

# Read a local compilation database. The output contains the effective settings.
rattle-migrate path/to/project build/from-db --project --compile-commands path/to/compile_commands.json
```

| Option | Effect |
| --- | --- |
| `--mode lazy` | Default. Apply bounded repairs such as initializing scratch arrays and checking string copies. List them in the report. |
| `--mode error` | Require review for repairs and enabled Clang warnings. Runtime safety checks remain in place. |
| `--project` | Combine the directory's `.c` files into one crate. Local headers are included by Clang. Use a directory with one program entry point. |
| `--unit FILE` | Limit a project to named C files. Repeat for each file, relative to the input directory. Headers stay available. |
| `--compile-commands FILE` | Read per-file standards, include paths and macros from a Clang compilation database in project mode. The importer never invokes a command from this file. |
| `--include FILE` | Preinclude a local header relative to the input root. Useful for standalone routines that rely on the caller’s types. |
| `--function NAME` | Select one function and its dependencies. Repeat for multiple roots. Combine with `--project` across files. |
| `--frontend auto` | Try the compact translator for simple C and use Clang for typed syntax, preprocessing and projects. Force `portable` or `clang` for reproducible interfaces. |
| `--bazel` | Generate a workspace and a native target for each emitted crate. |
| `--verify` | Generate the workspace and build all emitted targets using Rattle’s proof rules. This never runs the programs. |
| `--json` | Also print the complete report to standard output, including any configured macro values. |

See the [CMake walkthrough](examples/sensors/README.md#use-a-compilation-database) for an example. The importer accepts a subset of compiler options and rejects unsupported configuration. Keep both the report and captured command output private when macro definitions contain sensitive values.

## Read the result

Check `report.json` even when the command exits with status 1. The report includes the tool and schema versions, mode, C standard, counts, per-unit status, and any configuration flags. Each entry in `files` describes one independent file or the combined project.

| Status | What to do |
| --- | --- |
| `translated` | Open `output` relative to the report directory. Check `exports`, `warnings` and `repairs`, then compare behavior. |
| `declarations` | No function body or storage was emitted. Check whether the header needs an implementation macro or a companion C file. |
| `review` | Read `diagnostic`. Supply missing headers, narrow the scope, or design an explicit safe representation. This unit has no generated source. |

Exit **0** means at least one translated unit and no reviews. Exit **1** means some work needs review, no unit translated or a requested native build failed. Exit **2** indicates a setup, argument or filesystem error. The [agent guide](skills/rattle-port/SKILL.md) explains how to handle each case.

## Native Rattle build

[Bootstrap Rattle](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle#building-from-source) at `3237c1496bb7566637d2bacf51c67d8c984d4e56` and install Bazelisk as `bazel` or point `BAZEL` to Bazel 9.3.1. Set `RATTLE_ROOT` to the directory containing `bootstrap.sh` and `build/rattle`. The first run can download dependencies and build the standard library.

```sh
export RATTLE_ROOT=/absolute/path/to/rattle/rattle
export RATTLE_BAZEL_CACHE="$PWD/build/bazel-cache"
rattle-migrate --doctor --verify
rattle-migrate examples/sensors/input build/verified --project --mode error --verify --json
./build/verified/bazel-bin/units/project/port
```

`--doctor` checks the platform, compiles a small C example through Clang and runs the rustc compatibility check. Missing `rustfmt` is reported but optional. `--doctor --verify` also checks for Bazel and a bootstrapped compiler, and prints the expected versions. It checks availability only. Check the actual revision with `git -C "$RATTLE_ROOT" rev-parse HEAD`. The doctor exits 0 when ready or 2 on a failed check.

`RATTLE_BAZEL_CACHE` is optional. Set it to a trusted local directory to reuse Bazel downloads and successful proof actions across fresh workspaces. The cache can occupy several gigabytes. `RATTLE_JOBS` sets the job limit, which defaults to four.

Look for `native.status` equal to `passed` and check the target count in `report.json`. Each translated file has its own `native_build` status. A failed batch marks explicit failures and leaves the remaining targets unconfirmed. Failed builds leave generated source available for inspection.

If you already used `--bazel`, build from the generated directory directly.

```sh
cd build/my-port
bazel build --override_module=rattle="$RATTLE_ROOT" //units/project:port
./bazel-bin/units/project/port
```

Use `files[].bazel_target` for an individual target or `//units/...` for every generated target. A library has `src/lib.rt` and needs a caller to run. A binary has `src/main.rt`. A successful native proof build checks the generated program under [Rattle’s assumptions](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/THREAT_MODEL.md). It cannot establish that the translator preserved the intended C behavior.

## Examples

Run these from the repository root with the virtual environment active. The default compatibility checks strip only the dialect attribute and compile with `rustc`. Add `native` to run the same examples through Rattle and Bazel.

| Example | Command | Compared with C |
| --- | --- | --- |
| [Branchless UTF-8 decoder](examples/utf8/README.md) | `scripts/compare` | Code point, error bits and bytes consumed on 65,536 windows |
| [jsmn JSON parser](examples/jsmn/README.md) | `scripts/compare-jsmn` | Parser state and every token across 23,324 runs |
| [inih stream parser](examples/inih/README.md) | `scripts/compare-inih` | Callback transcript, bytes consumed and error line across 2,396 runs |
| [Multi-file sensors](examples/sensors/README.md) | `scripts/compare-sensors` | Three batches with wraparound and rejected readings, in strict mode |
| [TheAlgorithms/C](examples/algorithms/README.md) | `scripts/compare-algorithms build/algorithms` | Six programs, 16,384 arithmetic results and 1,712 allocation, table and stack cases |
| [libcsv, utf8.h and cJSON](examples/upstream/README.md) | `scripts/compare-upstream build/upstream` | 4,606 comparisons across 21 selected functions |

The last two rows require local copies of the pinned sources. Follow the links in the example column for checkout instructions. See [measurements and reproduction commands](benchmarks/README.md) for the pinned C samples, raw results and limitations.

## Local release checks

Use the active virtual environment at the repository root. The first two checks run the Python suite and the four bundled examples. Native checks require the toolchain above. Packaging needs `uv` and access to cached or downloadable build dependencies.

```sh
python -m pip install -e '.[clang,dev]'
scripts/check
scripts/check native
ruff check .
ruff format --check .
scripts/check-package
```

The package check builds a source archive, builds the wheel from it and installs the wheel in a clean environment outside the checkout. It checks the bundled runtime and agent skill, exercises the CLI and compares the installed sensor port against C. Repeat `--python` to check several interpreters in one run. Successful artifacts appear in `dist/`. The script never publishes a package.

## Limits

The tool supports many C idioms, including macros, fixed-width arithmetic, loops, switches, structs, typed allocations, nullable slices, linked nodes and some callbacks. It changes interfaces and storage ownership. The output has no C ABI guarantee. Review pointer contracts, configuration, diagnostics, I/O and any reliance on undefined behavior. Invalid bounds, null dereferences and signed arithmetic errors can stop a translated program.

Both modes leave unsupported operations for review. Examples include arbitrary pointer reinterpretation, unknown foreign calls, unions, bitfields, device access, synchronization and ambiguous lifetimes. The [design notes](DESIGN.md) cover the supported cases and limitations. Review third-party code in isolation before building or running it. Keep original copyright and license notices with ports. Upstream Rattle is a research preview.

[MIT](LICENSE) · [OMNET Systems](https://github.com/omnet-systems)
