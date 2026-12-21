# Reviewed TheAlgorithms/C examples

Use [TheAlgorithms/C at e5dad3f](https://github.com/TheAlgorithms/C/tree/e5dad3fa8def3726ec850ca66a7f51521f8ad393). The harness only executes the allowlisted files after checking their SHA-256 digests. The larger [coverage scans](../../benchmarks/README.md) never run the corpus.

```sh
git clone https://github.com/TheAlgorithms/C.git build/algorithms
git -C build/algorithms checkout --detach e5dad3fa8def3726ec850ca66a7f51521f8ad393
scripts/compare-algorithms build/algorithms
scripts/compare-algorithms build/algorithms native
```

Run from the repository root with the CLI installed. The native run requires [the bootstrapped toolchain](../../README.md#native-rattle-build). The [comparison script](../../scripts/compare-algorithms) uses a fresh directory and a C compiler for the reference. It stops on any difference in standard output or nonzero exit.

## Programs and arithmetic

The [first inventory](sources.sha256) covers six complete programs and four integer functions. It compares longest common subsequence, bucket sorting, decimal conversion, Armstrong numbers and Project Euler problems 4 and 6. The [C](driver.c) and [Rattle](driver.rt) drivers also check 4,096 input rows for integer square root, Tribonacci, range bitwise AND and Fibonacci. The 16,384 results stay within signed 32-bit arithmetic.

## Ownership and tables

The [second inventory](buffers.sha256) covers six additional routines. Both builds receive the [host declarations](../../benchmarks/fixtures/host.inc). The C driver includes the original sources, and the translator combines separate files with `--project`. The [C](buffers.c) and [Rattle](buffers.rt) drivers compare 1,712 records.

| Routine | Cases | Observable behavior |
| --- | ---: | --- |
| `plusOne` | 1,000 | Digits, result length and allocation versus reuse |
| `longestPalindrome` | 254 | Returned text and allocation versus reuse |
| `duplicateZeros` | 128 | All seven updated array elements |
| `letterCombinations` | 65 | Count and every row, including empty input |
| `solveSudoku` | 9 | Every cell of the completed boards |
| Stock span | 256 | Successive spans and release of generated stack nodes |

The palindrome source allocates only `sizeof(char *)` bytes. The test restricts inputs to one through seven characters on x86-64 so the result and terminator fit. The C comparisons use small bounded allocations and assume they succeed. The original sources retain their upstream behavior, including allocations left for process exit. No upstream files are redistributed here.
