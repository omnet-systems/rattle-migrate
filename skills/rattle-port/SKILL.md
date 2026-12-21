---
name: rattle-port
description: Migrate C files, functions or a multi-file C project to the Rust dialect of Rattle with rattle-migrate. Use for safe C ports, interpreting review diagnostics, and comparing generated .rt code with C.
---

# Migrate C to Rattle

Keep the original C intact. Target x86-64 Linux, Python 3.10+, Rust with rustc and preferably rustfmt, and Linux C development headers. Use an installed rattle-migrate, or from a checkout of [rattle-migrate](https://github.com/omnet-systems/rattle-migrate) install in an isolated environment with `python -m pip install '.[clang]'`. The extra supplies a Clang fallback. For a one-off run with uv, replace `rattle-migrate` in the commands below with `uvx --from 'rattle-migrate[clang] @ git+https://github.com/omnet-systems/rattle-migrate.git' rattle-migrate`. Use a reviewed revision when reproducibility matters.

Run `rattle-migrate --doctor --json` first. Resolve missing tools before migrating. When a trusted native toolchain is available, also check `rattle-migrate --doctor --verify`.

## Choose the unit

- For independent files, run `rattle-migrate INPUT FRESH_OUTPUT --bazel --json`. INPUT may be one file or a directory. Put output outside the input tree.
- For one program spread over .c files, add `--project`. Point to the smallest directory containing the translation units and headers. For a tree with unrelated programs or test mains, repeat `--unit src/main.c --unit src/lib.c` to choose the actual .c files. Supply the project's actual include paths relative to INPUT (`-Iinclude`) and macro choices (`-DFEATURE=1`, `-UOTHER`). Never execute build commands from untrusted source.
- With a compilation database, use `--project --compile-commands FILE` and inspect `compilation` in the report. Restrict to one program with `--unit`. For host-provided types, use `--include path/to/api.h` under INPUT. Never invent missing declarations. Keep macro values private when sharing results.
- To isolate a routine, add `--function NAME`, repeated for multiple roots. Check that the selected exports cover the user's request. Report omitted functions explicitly.
- The default `--mode lazy` applies bounded repairs and lists them. With `--mode error`, cases that need a repair stay open. Never weaken the requested mode to claim success.
- For a snippet, check every inferred standard header, forward declaration and record reconstructed from a leading API comment. Verify each against the real host contract. Prefer an explicit `--include` when the host header is available.

## Read the result

Read `FRESH_OUTPUT/report.json` even on exit 1. Resolve each `files[].output` relative to FRESH_OUTPUT. A `translated` result has passed a rustc metadata check with unsafe code forbidden, after removing the dialect line. It still needs behavior and native checks. Inspect `exports`, `warnings` and `repairs`. For `review`, use the diagnostic to fix build configuration or choose an explicit safe representation. `declarations` has no code. Exit 2 indicates setup or argument failure. Do not rerun into an existing output directory.

Work in a separate reviewed directory for manual ports. Avoid raw pointers, unsafe blocks, unchecked indexing, foreign calls and stubs. If a required ownership or error contract is ambiguous, name the missing information. Do not silently replace unsupported functionality. Preserve source licenses.

## Build the generated target

For a reviewed input on x86-64 Linux, use a bootstrapped Rattle checkout at `bazel.rattle_revision` in the report and Bazelisk. Set `RATTLE_ROOT` to the absolute path of the rattle directory containing bootstrap.sh and build/rattle. In FRESH_OUTPUT run `bazel build --override_module=rattle="$RATTLE_ROOT" //units/...` or use one `files[].bazel_target`. For a fresh translation, `--verify --json` builds all emitted targets and reports `native.status`. Require `passed` and confirm that the requested units were emitted. The CLI never executes the generated programs. A failed proof or missing toolchain must be reported. Do not turn off proofs to report a successful native verification.

## Recover the contract

- Record target widths, signedness, caller assumptions, ownership, error values and all observable writes. Record which configuration of conditional compilation is used. Check each macro expansion for repeated evaluation and side effects before turning it into a function.
- For a pointer and a count, check whether the count means bytes or elements, whether zero allows null, and whether the callee retains the buffer. Use a slice for a bounded borrow. Require disjoint writable regions before introducing separate mutable references. For overlapping copies use one buffer and indices, preserving direction. Keep allocation and release on the same side of a foreign boundary.
- A returned pointer into an argument can become a suffix of that slice with an explicit lifetime, or an offset. Document the caller change. If callers require a C ABI, isolate the boundary and check layout, alignment, calling convention and symbol export with the actual target toolchain. Stop if these cannot be established.
- For a `CBufferResult`, match both the borrowed offset and the owned vector. Check the named input for the offset, the returned length and the outer null case. A consuming cleanup function takes the owner by value. Test that callers never reuse it afterward.
- Apply integer promotions **before** the operation. On x86-64 Linux a pair of unsigned bytes adds as signed 32-bit integers. Narrow only on assignment or cast. Use wrapping operations for unsigned arithmetic at the promoted width. Exclude invalid shift counts and signed overflow from equivalence claims.
- In a C for-loop, continue runs the increment before the next test. Preserve that edge. Check switch fallthrough, early returns and cleanup after every exit. Bound sentinel scans by the available slice. Report any new error path explicitly.

## Worked example

For a loop accumulating `acc += SCALE(*p++)` with `#define SCALE(x) ((x)*2+1)`, an unsigned byte input and a uint16_t accumulator, confirm the macro evaluates its argument once. Require a readable buffer of exactly the caller-specified length. The largest intermediate sum is 65535 + 511, which fits i32.

```rust
#![dialect(Rust)]
pub fn scaled_sum(bytes: &[u8]) -> u16 {
    let mut acc = 0u16;
    for &byte in bytes {
        acc = ((acc as i32) + (byte as i32) * 2 + 1) as u16;
    }
    acc
}
```

Check empty input, a zero byte, a 255 byte and 200 copies of 255. Expected results are 0, 1, 511 and 36664. A macro that evaluates x twice needs a fresh analysis.

## Close the review

Use an independently compiled C oracle on defined inputs. Compare return values, output buffers, error flags and consumed lengths. Include zero, boundaries, malformed inputs within the contract and seeded random samples. Keep the smallest mismatch as a regression. Check the .rt file with Rattle and record the toolchain revision, proof mode, command, results and remaining assumptions. For a compatibility build, remove only the dialect line and compile with `rustc --edition 2021 -Funsafe_code -Coverflow-checks=yes`. Exercise only reviewed code in an isolated environment. Label rustc-only compatibility checks separately. Never infer proof from agreement on test vectors. Report the generated paths, commands, coverage, changed interfaces, handling of invalid inputs, and unresolved caller assumptions.
