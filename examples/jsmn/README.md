# jsmn JSON tokenizer

This example uses the complete unmodified [jsmn header](input/jsmn.h) from [zserge/jsmn at 25647e6](https://github.com/zserge/jsmn/tree/25647e692c7906b96ffd2b05ca54c097948e879c). The original MIT notice is at the top of the header. The comparison checks its digest before compiling it.

```sh
rattle-migrate examples/jsmn/input/jsmn.h build/jsmn --bazel
scripts/compare-jsmn
```

The [Rattle driver](driver.rt) passes a one-element parser slice, a byte slice, the input length, an optional output slice and the available token count. A null token pointer requests a count only. The [C oracle](oracle.c) records the same return code, parser cursor, next token, parent position and all allocated token fields, including on parser errors.

The 833 distinct byte strings include valid JSON, malformed escapes, non-ASCII data, truncations, nested arrays and deterministic generated documents. Each input uses count-only mode and output capacities of 0, 1, 2, 4, 16 and 128. The script repeats all seven cases with both settings of `JSMN_STRICT` and `JSMN_PARENT_LINKS`. These 23,324 comparisons check agreement with this version of jsmn. They make no general claim about JSON conformance.

Run `scripts/compare-jsmn native` for the proof build.
