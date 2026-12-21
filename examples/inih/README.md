# inih stream reader

[Ben Hoyt’s inih](https://github.com/benhoyt/inih/tree/523093ea012a3591550a676f9d811557a1243ee0) is a C parser for configuration files. The [implementation](input/ini.c), [header](input/ini.h) and [BSD license](input/LICENSE.txt) are unchanged. The comparison verifies their [digests](sources.sha256).

From the repository root with the CLI installed, run

```sh
rattle-migrate examples/inih/input build/ini --project --function ini_parse_stream --bazel
scripts/compare-inih
```

The selected routine includes its helpers for whitespace, line endings, inline comments and bounded string copying. The filesystem and string wrappers are outside this selection. The reader and handler become optional safe function values. A reader fills the supplied slice and reports an optional offset. The [driver](driver.rt) uses byte slices for the stream cursor and caller state. The translated handler borrows read-only field values during a call. It cannot retain references or modify the C value in place.

The [C oracle](oracle.c) and Rattle driver read the same length-prefixed inputs. They emit each callback's section, key and value as hex bytes, then the parser result, bytes consumed and callback count. The handler deliberately rejects the key `fail`. Cases cover a BOM, CRLF, embedded NUL, non-ASCII bytes, malformed section headers, continued values, long lines and deterministic generated text.

Each of 599 inputs runs under four configurations. The default is followed by line-number callbacks, early exit with inline comments disabled, and multiline values and BOM handling disabled. That gives 2,396 comparisons. Add `native` to the comparison command for the proof build.
