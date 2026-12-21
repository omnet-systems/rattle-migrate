# Selected functions from three C libraries

[The local comparison script](../../scripts/compare-upstream) checks 21 entry points against three pinned upstream implementations. It copies only the five files in [the digest list](sources.sha256) to a temporary directory and checks each digest before compiling. It never runs upstream build scripts. No upstream library source is bundled with this example.

| Source at the tested revision | Scope | Comparisons |
| --- | --- | ---: |
| [libcsv](https://github.com/rgamble/libcsv/tree/b1d5212831842ee5869d99bc208a21837e4037d5) | `csv_write`, `csv_write2` | 1,072 |
| [utf8.h](https://github.com/sheredom/utf8.h/tree/470c80dabf32bbb92ec98aa8efe423f72c2d877e) | 15 length, comparison, validation, case and code point routines | 1,479 |
| [cJSON](https://github.com/DaveGamble/cJSON/tree/6d9f2443ab071f86e5d9b43025a40929ec41c46c) | `cJSON_Minify`, `parse_hex4`, `compare_double`, `case_insensitive_strcmp` | 2,055 |

## Reproduce locally

From the repository root with the CLI installed, prepare these checkouts once. The comparisons use local files thereafter.

```sh
mkdir -p build/upstream
git clone https://github.com/rgamble/libcsv.git build/upstream/libcsv
git -C build/upstream/libcsv checkout --detach b1d5212831842ee5869d99bc208a21837e4037d5
git clone https://github.com/sheredom/utf8.h.git build/upstream/utf8.h
git -C build/upstream/utf8.h checkout --detach 470c80dabf32bbb92ec98aa8efe423f72c2d877e
git clone https://github.com/DaveGamble/cJSON.git build/upstream/cJSON
git -C build/upstream/cJSON checkout --detach 6d9f2443ab071f86e5d9b43025a40929ec41c46c

scripts/compare-upstream build/upstream
scripts/compare-upstream build/upstream native
```

The first command uses rustc compatibility mode. The second needs [the native toolchain](../../README.md#native-rattle-build) and requires Rattle proof builds. Add `--suite csv`, `--suite unicode` or `--suite json` to run one library. The script requests each root with `--function` and checks the exported names. It compiles an independent C driver with the original source and a matching driver with the generated Rattle code. Inputs include fixed edge cases and pseudorandom cases with seed `20261221`. A mismatch reports the frame number, bytes and outputs.

## What the checks cover

- The CSV drivers compare required length, short writes, a missing source, custom quoting, embedded zeros and every byte of a prefilled destination, including unused space. See [C](csv.c) and [Rattle](csv.rt).
- The Unicode drivers compare lengths, case conversions, invalid byte offsets, code point widths and the bytes written for capacities from zero through four. Both provide zero padding for lookahead. The complete list of selected functions is in [the script](../../scripts/compare-upstream). See [C](unicode.c) and [Rattle](unicode.rt).
- The JSON drivers compare the entire minified buffer, four hexadecimal digits, close floating-point values and string comparisons with shared, distinct and null arguments. Some helpers are internal to cJSON. The tests exercise comments, quotes, escapes and empty strings. See [C](json.c) and [Rattle](json.rt).

The full translation units still need review. At these revisions the first unresolved returns are a pointer into a static error table in `csv_strerror`, a search result in `utf8str` and a pointer into global error state in `cJSON_GetErrorPtr`. These comparisons establish behavior only for the listed scope and inputs. CSV parsing, a full JSON parser and the unselected Unicode routines remain outside the results.

Keep upstream notices with any redistributed code. The tested sources use the [LGPL 2.1 or later](https://github.com/rgamble/libcsv/blob/b1d5212831842ee5869d99bc208a21837e4037d5/libcsv.c), [Unlicense](https://github.com/sheredom/utf8.h/blob/470c80dabf32bbb92ec98aa8efe423f72c2d877e/LICENSE) and [MIT license](https://github.com/DaveGamble/cJSON/blob/6d9f2443ab071f86e5d9b43025a40929ec41c46c/LICENSE), respectively.
