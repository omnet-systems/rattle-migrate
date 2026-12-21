"""Bounded, streaming stdin conversions for the supported scanf subset."""

import re

from .model import fail, strip
from .values import literal_bytes

# Keep lookahead in stdin's shared buffer so the next call sees the delimiter.
SCAN = """
fn c_peek(input: &mut impl std::io::BufRead) -> i32 {
    let bytes = input.fill_buf().expect("stdin read failed");
    if bytes.is_empty() { -1 } else { bytes[0] as i32 }
}

fn c_space(input: &mut impl std::io::BufRead) {
    loop {
        match c_peek(input) {
            9..=13 | 32 => input.consume(1),
            _ => break,
        }
    }
}
"""

NUMBER = """
fn c_decimal(input: &mut impl std::io::BufRead) -> Option<i128> {
    let sign = c_peek(input);
    if sign == 43 || sign == 45 { input.consume(1); }
    let mut value = 0i128;
    let mut any = false;
    loop {
        let next = c_peek(input);
        if next < 48 || next > 57 { break; }
        any = true;
        input.consume(1);
        value = value.checked_mul(10).and_then(|v| v.checked_add((next - 48) as i128))
            .expect("decimal input overflow");
    }
    if any { Some(if sign == 45 { -value } else { value }) } else { None }
}
"""

WORD = """
fn c_word(input: &mut impl std::io::BufRead, buffer: &mut [i8], limit: usize) {
    let mut n = 0usize;
    while n < limit {
        let b = c_peek(input);
        if b < 0 || b == 32 || (b >= 9 && b <= 13) { break; }
        assert!(n + 1 < buffer.len(), "scanf word does not fit destination");
        buffer[n] = b as i8;
        input.consume(1);
        n += 1;
    }
    buffer[n] = 0;
}
"""


def scan(ctx, node, args):
    fmt = strip(args[0])
    if fmt.get("kind") != "StringLiteral":
        fail(node, "scanf requires a literal format")
    text = literal_bytes(fmt).decode("ascii")
    helpers = ctx.program.helpers
    helpers["scan"] = SCAN
    label = ctx.fresh("scan")
    lines = [
        "use std::io::{BufRead, Write};",
        'std::io::stdout().flush().expect("stdout flush failed");',
        "let c_stdin = std::io::stdin();",
        "let mut c_input = c_stdin.lock();",
        "let mut c_count = 0i32;",
        f"'{label}: {{",
    ]
    index = 1
    pos = 0
    while pos < len(text):
        match = re.compile(r"\s+|%(?:(?:hh|h|l|ll|z)?[du]|[0-9]*s|c)").match(text, pos)
        if not match:
            fail(node, "unsupported scanf conversion")
        pos = match.end()
        spec = match[0]
        if spec != "%c":
            lines.append("c_space(&mut c_input);")
        if spec.isspace():
            continue
        if index >= len(args):
            fail(node, "missing scanf destination")
        target = ctx.ptr(args[index])
        index += 1
        lines.append(
            f"if c_peek(&mut c_input) < 0 {{ if c_count == 0 {{ c_count = -1; }} break '{label}; }}"
        )
        if spec[-1] == "s":
            helpers["word"] = WORD
            width = spec[1:-1] or "usize::MAX"
            if width == "usize::MAX":
                ctx.warn("bounded an unqualified scanf %s by its destination", repair=True)
            lines.append(f"c_word(&mut c_input, {target.borrow(True)}, {width});")
        elif spec == "%c":
            lines.append(f"{target.element()} = c_peek(&mut c_input) as i8; c_input.consume(1);")
        else:
            helpers["decimal"] = NUMBER
            t = target.item.rust
            number = f'{t}::try_from(c_num).expect("scanf number out of range")'
            if spec[-1] == "u":
                number = f'if c_num < 0 {{ (0{t}).wrapping_sub({t}::try_from(-c_num).expect("scanf number out of range")) }} else {{ {number} }}'
            lines.append(
                "match c_decimal(&mut c_input) { "
                f"Some(c_num) => {{ {target.element()} = {number}; }}, None => break '{label} }}"
            )
        lines.append("c_count += 1;")
    if index != len(args):
        fail(node, "unused scanf destination")
    lines.append("} c_count")
    return "{ " + "\n".join(lines) + " }"
