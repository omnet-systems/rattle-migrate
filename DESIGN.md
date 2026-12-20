# Translation design and checks

[The language guide](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md) permits ordinary code inside a Rust dialect module. This allows comparison with rustc during a long compiler bootstrap. Only the native build exercises the Rattle frontend. Neither test proves equivalence to C.

## Boundaries

[pycparser](https://github.com/eliben/pycparser) supplies a C syntax tree. A limited prelude recognizes fixed-width types without reading host headers. Each function signature is collected before lowering any bodies. Expression lowering carries a target type with each emitted value. Small integers promote to i32, mixed arithmetic uses a common width, and assignment narrows last. Unsigned addition, subtraction and multiplication wrap. Signed overflow and invalid shifts remain outside the defined input domain.

Keep language-specific semantics inside each frontend. A C++ implementation will need type-resolved calls, destructor order, reference lifetimes and exception paths. A Rust implementation can begin with the upstream dialect compatibility tests and report unsupported dependencies and macros. Run each through the same directory and report tests. Avoid routing either language through the C parser.

## Broader sample

A scan of [TheAlgorithms/C at e5dad3f](https://github.com/TheAlgorithms/C/tree/e5dad3fa8def3726ec850ca66a7f51521f8ad393) found 428 non-hidden .c and .h files. Seven translated, four had declarations only and 417 required review. All seven compiled with the rustc compatibility check. The three programs below also ran against their C versions with matching standard output. The [comparison harness](scripts/compare-algorithms) also checks 4,096 input rows for the four functions in leetcode/src (69, 201, 509 and 1137). All 16,384 results agreed with C in the rustc compatibility build.

| File | Output |
| --- | --- |
| math/armstrong_number.c | True and False on separate lines |
| project_euler/problem_4/sol.c | 906609 |
| project_euler/problem_6/sol.c | 25164150 |

To repeat the scan with the CLI installed, use a fresh directory.

```sh
git clone https://github.com/TheAlgorithms/C.git algorithms
git -C algorithms checkout --detach e5dad3fa8def3726ec850ca66a7f51521f8ad393
rattle-migrate algorithms scan
```

Expect exit 1. Inspect scan/report.json. The source project retains its own license. No files from that project are bundled here.

After the scan, compare the seven reviewed files from the pinned checkout.

```sh
scripts/compare-algorithms algorithms rustc
```

The script copies only the listed sources to a temporary directory and checks their [digests](examples/algorithms/sources.sha256) before translation and execution. It runs no upstream build script. The [C driver](examples/algorithms/driver.c) and [Rattle driver](examples/algorithms/driver.rt) cover integer square root, Tribonacci, range bitwise AND and Fibonacci. The inputs keep arithmetic within signed 32-bit range. The four independent function bodies are combined into a single test executable. To use the bootstrapped toolchain, set RATTLE_ROOT as in the [decoder instructions](examples/utf8/README.md) and pass native as the second argument.
