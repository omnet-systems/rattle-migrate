# Branchless UTF-8 decoder

The complete library from [skeeto/branchless-utf8 at e4d82fd](https://github.com/skeeto/branchless-utf8/tree/e4d82fd5ddae98658f8c129006e3bc5acd0ae9f1) lives in a single [header](input/utf8.h). The vendored header and [Unlicense](input/UNLICENSE) are unchanged. The translation covers the decoder, excluding upstream benchmark and test infrastructure.

The generated function accepts a slice with at least four accessible bytes, a mutable u32 for the code point and a separate mutable i32 for errors. Pass three trailing zero bytes after the end of a stream and stop at the original length. The returned suffix indicates how far the decoder advanced. A nonzero error signals invalid input. The [benchmark](../../benchmarks/README.md) measures a separate stream of inputs.

## Reproduce from the project root

```sh
scripts/compare rustc
```

The [C oracle](oracle.c) and [Rattle driver](driver.rt) enumerate every pair of first and second bytes. For each pair the other two bytes come from fixed arithmetic on the pair. The comparison checks the code point, exact error bits and consumed length even for invalid inputs. It samples 65,536 of 2³² four-byte windows. It is neither exhaustive nor a proof.

## Native toolchain

On x86-64 Linux, [bootstrap the pinned Rattle revision](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle#building-from-source). Set the root to the directory with bootstrap.sh. Install Bazelisk as `bazel`.

```sh
export RATTLE_ROOT=/path/to/rattle/rattle
scripts/compare native
```

The native command builds the regenerated decoder together with the comparison driver using the default Rattle proof rules. For a standalone generated program, use `scripts/native-build path/to/main.rt ./program`. The explicit `--unproved` development option skips proofs and carries no Rattle safety guarantee.
