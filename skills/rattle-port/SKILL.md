---
name: rattle-port
description: Resolve C units marked for review by rattle-migrate. Use for macros, pointer aliasing, ABI changes, control flow and integer conversions when porting to the Rust dialect of Anthropic Rattle.
---

# Port a rejected C unit

Read `OUTPUT/report.json`. Select an item in `files` with `status` equal to `review`. Inspect its `source` relative to INPUT and follow the first `diagnostic`. Start with leaf functions. A rejection stops translation of the whole file, so check the remaining functions too.

Keep the original immutable. Use a separate reviewed directory for hand ports. For mechanical fixes, rerun `rattle-migrate INPUT FRESH_OUTPUT` and compare the two reports. Do not run build files, generated shell fragments or unreviewed programs from the input. Only compile trusted, reviewed sources and harnesses.

## Recover the contract

- Record target widths, signedness, caller assumptions, ownership, error values and all observable writes. Record which configuration of conditional compilation is used. Check each macro expansion for repeated evaluation and side effects before turning it into a function.
- For a pointer and a count, check whether the count means bytes or elements, whether zero allows null, and whether the callee retains the buffer. Use a slice for a bounded borrow. Require disjoint writable regions before introducing separate mutable references. For overlapping copies use one buffer and indices, preserving direction. Keep allocation and release on the same side of a foreign boundary.
- A returned pointer into an argument can become a suffix of that slice with an explicit lifetime, or an offset. Document the caller change. If callers require a C ABI, isolate the boundary and check layout, alignment, calling convention and symbol export with the actual target toolchain. Stop if these cannot be established.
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

Use an independently compiled C oracle on defined inputs. Compare return values, output buffers, error flags and consumed lengths. Include zero, boundaries, malformed inputs within the contract and seeded random samples. Keep the smallest mismatch as a regression. Check the .rt file with Rattle and record the toolchain revision, proof mode, command, results and remaining assumptions. Label rustc-only compatibility checks separately. Never infer proof from agreement on test vectors. Leave an unresolved item open if caller assumptions are missing.
