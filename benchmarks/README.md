# C coverage and performance

## Coverage

The scans use [TheAlgorithms/C at e5dad3f](https://github.com/TheAlgorithms/C/tree/e5dad3fa8def3726ec850ca66a7f51521f8ad393). They check each input against the [151 routines](routines.sha256) or [71 algorithms](algorithms.sha256) digest list. Each file is an independent translation unit. The two routine rows use the same files, so their counts overlap.

| Input | Before | Default now | With repairs | Strict now | Review in default mode |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standalone routines | 74/151 | [121/151 (80.1%)](results/routines.json) | 92 | [29/151](results/routines-strict.json) | 30 |
| Routines with the [host header](fixtures/host.inc) | 108/151 | [137/151 (90.7%)](results/routines-host.json) | 42 | [95/151](results/routines-host-strict.json) | 14 |
| Algorithms | 67/71 | [67/71 (94.4%)](results/algorithms.json) | 36 | [31/71](results/algorithms-strict.json) | 4 |

Every translated target in each default run passed its native proof build with Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1. All three reports have zero failed or unconfirmed targets. The scans verified builds only. [Differential tests](../README.md#examples) independently checked behavior for selected programs.

The starting point is commit [6c44716](https://github.com/omnet-systems/rattle-migrate/commit/6c44716), using the same manifests and automatic frontend selection. The default reports include the repairs for every affected translation and diagnostics for unresolved files. Strict mode used a separate invocation with `--mode error`. Its emitted sources matched the corresponding default outputs byte for byte. The local scans used Python 3.13.11, the Zig 0.15.2 fallback with Clang 20.1.2, and rustc 1.96.0.

Standalone coverage rose by 47 files. Of the 92 repaired translations, 82 needed a missing standard declaration and 19 used a complete self-linked record from a leading API comment. These groups overlap in 18 files. The [host header](fixtures/host.inc) supplies standard headers and the linked-list and tree definitions expected by many exercises. It changes the compilation context. Use the actual project's headers for a real migration.

All 74 previously successful standalone files still translated. The same 47 of those files needed repairs, with 61 messages compared with 81 previously. Removing 17 toolchain header lookup warnings accounts for most of the difference. With the host header, 3 of the original 108 successes now pass without repairs. They initialize fresh buffers through complete, ordered writes.

The remaining 14 host-assisted reviews include seven duplicate function definitions, two invalid C declarations or returns, an external judge callback, and four unresolved storage or lifetime contracts. The algorithms still include a nested pointer qualifier mismatch, an ambiguous pointer return, a clock call and an inconsistent format string. The scans keep these inputs in the denominator.

## Reproduce a scan

From the repository root with the CLI installed, use the [pinned checkout instructions](../examples/algorithms/README.md) and [native setup](../README.md#native-rattle-build). The native scan builds all emitted targets under the default proof rules. It never executes a corpus program.

```sh
scripts/scan build/algorithms --suite routines --native > routines.json
scripts/scan build/algorithms --suite routines --with-host --native > routines-host.json
scripts/scan build/algorithms --suite algorithms --native > algorithms.json

scripts/scan build/algorithms --suite routines --mode error > routines-strict.json
scripts/scan build/algorithms --suite routines --with-host --mode error > routines-host-strict.json
scripts/scan build/algorithms --suite algorithms --mode error > algorithms-strict.json
```

Omit `--native` to run only the compatibility checks. Add `--workspace build/new-directory` to retain generated files and the full migration report. Every invocation needs a fresh workspace. The scan script expects some reviews, validates the input inventory and exits unsuccessfully if a requested native build fails. For actual execution, see [the reviewed examples](../README.md#examples).

## Local performance results

On this Intel Core 7 150U running x86-64 Linux, native Rattle took 14.4% less time than C on inih and 20.1–32.8% more on the other three workloads. These comparisons use each example's own driver and iteration count. They describe this machine and input mix.

| Workload | C (ms) | rustc (ms) | Native Rattle (ms) | Native time / C time | Migration CLI (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| UTF-8 | 109.735 | 119.191 | 145.695 | 1.328× | 90.835 |
| Sensors | 94.868 | 119.814 | 124.916 | 1.317× | 157.930 |
| jsmn | 150.091 | 162.154 | 180.284 | 1.201× | 173.260 |
| inih | 177.623 | 156.507 | 151.985 | 0.856× | 192.622 |

The table gives medians of [15 runtime trials per backend](results/runtime.json) and [9 separate CLI trials](results/migration.json). All checksums matched C. The generated source hashes matched across both modes. The toolchain used GCC 15.2, rustc 1.96.0 and Rattle `3237c14`. The CPU governor was `powersave`.

The [initial runtime measurements](results/runtime-initial.json) varied more on sensors and jsmn, so we repeated the entire comparison, including the [CLI measurements](results/migration-initial.json). The table uses the second run. Runtime medians changed by less than 2.4% between runs. We retained every measured sample, including one 212 ms native UTF-8 trial. During the second run, the sibling hardware thread averaged about 98% idle. Desktop processes were still running.

## Performance method

The [local harness](../scripts/benchmark) has separate runtime and migration modes. Runtime compares the reviewed [C and Rattle drivers](drivers) for the four bundled examples. A native run builds C, the generated code with rustc, and a proof-checked whole-program Rattle binary. Each backend must produce exactly the same checksum. Migration mode measures the complete CLI through parsing, lowering, formatting when applicable, rustc checking and writing a fresh output directory.

| Workload | Iterations per runtime trial | Checksum input |
| --- | ---: | --- |
| UTF-8 | 30,000,000 | Decoded code point, errors and bytes consumed |
| Sensors | 20,000,000 | Moving average and accepted and rejected counts |
| jsmn | 1,500,000 | Parser position and token fields |
| inih | 500,000 | Callback data from each parsed configuration |

Use a quiet machine and choose an available logical CPU. These commands pin each measured process to CPU 2. Replace it with a CPU in the current affinity mask if necessary.

```sh
PYTHONHASHSEED=0 scripts/benchmark --native --cpu 2 --repeat 15 > runtime.json
PYTHONHASHSEED=0 scripts/benchmark --migration --cpu 2 --repeat 9 > migration.json
```

The three-way comparison targets x86-64-v3. C uses `-O3`, rustc uses optimization level 3 with overflow checks, and Rattle uses a whole-program optimized build with fallback disabled. The runtime experiment excludes compilation and proofs. One warmup per backend is excluded, then execution order rotates. Timings include program startup, output and process exit. The JSON preserves individual samples, medians, ranges and ratios to the C median. A ratio above one means the measured program took longer.

Migration timings include a fresh CLI process and output directory per trial. They exclude native compilation and proofs. The harness checks the generated source digest on each repetition. Compare the `generated_sha256` values in the two reports to verify that both modes used the same translated body. Results depend on the hardware, toolchain, power management and input mix.
