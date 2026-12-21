"""Safe equivalents of supported C library calls. Never emit FFI."""

from dataclasses import replace

from . import callbacks, input, output, storage
from .model import fail, has_side_effects, is_null, ref, strip
from .values import Pointer, literal_bytes

MATH = {
    "sqrt": "sqrt",
    "floor": "floor",
    "ceil": "ceil",
    "round": "round",
    "fabs": "abs",
    "trunc": "trunc",
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "asin": "asin",
    "acos": "acos",
    "atan": "atan",
    "log": "ln",
    "log2": "log2",
    "log10": "log10",
    "exp": "exp",
    "pow": "powf",
    "atan2": "atan2",
    "hypot": "hypot",
    "cbrt": "cbrt",
    "fmod": "%",
}

CTYPE = {
    "isalpha": "is_ascii_alphabetic",
    "isalnum": "is_ascii_alphanumeric",
    "isdigit": "is_ascii_digit",
    "isupper": "is_ascii_uppercase",
    "islower": "is_ascii_lowercase",
    "isxdigit": "is_ascii_hexdigit",
    "ispunct": "is_ascii_punctuation",
    "tolower": "to_ascii_lowercase",
    "toupper": "to_ascii_uppercase",
}


def call(ctx, n, key, args, discard):
    helpers = ctx.program.helpers
    if key in ("sprintf", "snprintf") and len(args) >= (3 if key == "snprintf" else 2):
        bounded = key == "snprintf"
        fmt = output.formatted(ctx, n, args[2 if bounded else 1 :], buffer=True)
        if not bounded:
            ctx.warn("bounded sprintf by its destination", repair=True)
        limit = f"Some(({ctx.val(args[1])}) as usize)" if bounded else "None"
        ctx.program.helper("format")
        dest = ctx.ptr(args[0])
        if not dest.base and bounded and strip(args[1]).get("value") == "0":
            return f"({fmt}.len() as i32)"
        return f"{{ let c_text = {fmt}; c_format({dest.borrow(True)}, {limit}, &c_text) }}"
    if key in ("memmove", "memcpy", "memset") and len(args) == 3 and discard:
        return storage.memory(ctx, n, key, args)
    if (
        key in ("strcpy", "strcat", "strncpy")
        and len(args) == (3 if key == "strncpy" else 2)
        and discard
    ):
        ctx.program.helper("copy_string")
        start = "0usize"
        if key == "strcat":
            ctx.program.helper("strlen")
            start = "c_strlen(c_dest)"
        if key != "strncpy":
            ctx.warn(f"bounded {key} by its destination", repair=True)
        limit = f"Some(({ctx.val(args[2])}) as usize)" if key == "strncpy" else "None"
        return (
            f"{{ let c_dest = {ctx.ptr(args[0]).borrow(True)}; let c_start = {start}; "
            f"c_copy_string(&mut c_dest[c_start..],{ctx.read_buffer(args[1])}, {limit}); }}"
        )
    if key in ("strcmp", "strncmp") and len(args) == (2 if key == "strcmp" else 3):
        ctx.program.helper("compare")
        limit = f"({ctx.val(args[2])}) as usize" if key == "strncmp" else "usize::MAX"
        return f"c_compare({ctx.read_buffer(args[0])},{ctx.read_buffer(args[1])},{limit})"
    if (key in ("strchr", "strrchr", "strstr") and len(args) == 2) or (
        key == "memchr" and len(args) == 3
    ):
        return search(ctx, n, key, args)
    if key == "memcmp" and len(args) == 3:
        left, right = (ctx.ptr(arg) for arg in args[:2])
        if any(p.item.tag not in ("i8", "u8") for p in (left, right)):
            fail(n, "memcmp needs two byte slices")
        ctx.program.warn(
            "memcmp returns a difference of unsigned bytes. Only its sign is portable."
        )
        return (
            f"{{ let c_left = {left.borrow()}; let c_right = {right.borrow()}; "
            f"let c_n = ({ctx.val(args[2])}) as usize; let mut c_cmp = 0i32; "
            "for c_i in 0..c_n { c_cmp = (c_left[c_i] as u8 as i32) - (c_right[c_i] as u8 as i32); "
            "if c_cmp != 0 { break; } } c_cmp }"
        )
    if key == "strnlen" and len(args) == 2:
        ctx.program.helper("strlen")
        return f"(c_strnlen({ctx.read_buffer(args[0])}, ({ctx.val(args[1])}) as usize) as u64)"
    if key == "qsort" and len(args) == 4 and discard:
        return callbacks.sort(ctx, n, args)
    if key == "rand" and not args:
        return "c_state.c_rng.sample()"
    if key == "srand" and len(args) == 1:
        return f"{{ c_state.c_rng = CSequence::seeded({ctx.val(args[0])}); }}"
    if key == "time" and len(args) == 1 and is_null(args[0]):
        return "(std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs() as i64)"
    if key in ("atoi", "atol", "atoll") and len(args) == 1:
        ctx.program.helper("atoi")
        return f"(c_integer({ctx.read_buffer(args[0])}) as {ctx.types.of(n).rust})"
    if key == "getchar" and not args:
        helpers["scan"] = input.SCAN
        return (
            "{ use std::io::BufRead; let c_stdin = std::io::stdin(); let mut c_input = c_stdin.lock(); "
            "let c_b = c_peek(&mut c_input); if c_b >= 0 { c_input.consume(1); } c_b }"
        )
    if key == "fgets" and len(args) == 3 and ref(args[2]).get("name") == "stdin":
        helpers["scan"] = input.SCAN
        ctx.program.helper("fgets")
        if has_side_effects(args[0]):
            fail(n, "capture the destination of fgets before the call")
        p = ctx.ptr(args[0])
        return Pointer(
            p.base,
            p.item,
            f"if c_read_line({p.borrow(True)}, {ctx.val(args[1])}) {{ {p.option} }} else {{ None }}",
        )
    if key == "scanf" and args:
        return input.scan(ctx, n, args)
    if key == "free" and len(args) == 1:
        return storage.release(ctx, args[0])
    if key == "__assert_fail" and len(args) == 4:
        if any(
            strip(a).get("kind")
            not in ("IntegerLiteral", "StringLiteral", "PredefinedExpr", "UnaryOperator")
            for a in args
        ):
            fail(n, "nonliteral assert failure")
        return 'panic!("C assertion failed")'
    if key == "perror" and len(args) == 1 and n["id"] in ctx.allocation_errors:
        prefix = literal_bytes(strip(args[0])).split(b"\0")[0].decode("utf8")
        ctx.warn(
            "replaced perror on a null allocation with a fixed allocation diagnostic, independent of errno",
            repair=True,
        )
        message = (prefix + ": " if prefix else "") + "Cannot allocate memory"
        return f'eprintln!("{{}}", {output.quoted(message)})'
    if key == "abort" and not args:
        return 'panic!("C abort")'
    if key == "exit" and len(args) == 1:
        return f"std::process::exit({ctx.val(args[0])})"
    if key in ("printf", "fprintf") and discard and args:
        errors = output.stream(n, args[0]) if key == "fprintf" else "false"
        return output.formatted(ctx, n, args[1:] if key == "fprintf" else args, errors=errors)
    if key in ("puts", "fputs") and discard and len(args) == (1 if key == "puts" else 2):
        for helper in ("write", "strlen", "text"):
            ctx.program.helper(helper)
        errors = output.stream(n, args[1]) if key == "fputs" else "false"
        newline = "c_write(&[10u8], false);" if key == "puts" else ""
        return f"{{ c_write(&c_text_bytes({ctx.read_buffer(args[0])},usize::MAX), {errors}); {newline} }}"
    if key in ("putchar", "fputc") and len(args) == (1 if key == "putchar" else 2):
        ctx.program.helper("write")
        errors = output.stream(n, args[1]) if key == "fputc" else "false"
        return f"{{ let c_byte = ({ctx.val(args[0])}) as u8; c_write(&[c_byte], {errors}); c_byte as i32 }}"
    if key == "strlen" and len(args) == 1:
        ctx.program.helper("strlen")
        return f"(c_strlen({ctx.read_buffer(args[0])}) as u64)"
    if key in ("abs", "labs", "llabs") and len(args) == 1:
        return f'({ctx.val(args[0])}).checked_abs().expect("signed C overflow")'
    if key in ("isspace", "isblank", "isprint", "iscntrl", "isgraph") and len(args) == 1:
        pattern, mask = {
            "isspace": ("9..=13 | 32", 8192),
            "isblank": ("9 | 32", 1),
            "isprint": ("32..=126", 16384),
            "iscntrl": ("0..=31 | 127", 2),
            "isgraph": ("33..=126", 32768),
        }[key]
        return f"(if matches!({ctx.val(args[0])}, {pattern}) {{ {mask}i32 }} else {{ 0i32 }})"
    if key in CTYPE and len(args) == 1:
        op = CTYPE[key]
        eof = "-1" if key.startswith("to") else "0"
        mask = {
            "isupper": 256,
            "islower": 512,
            "isalpha": 1024,
            "isdigit": 2048,
            "isxdigit": 4096,
            "ispunct": 4,
            "isalnum": 8,
        }.get(key, 1)
        return (
            f"{{ let c_ch = {ctx.val(args[0])}; if c_ch == -1 {{ {eof}i32 }} else "
            f"{{ ((c_ch as u8).{op}() as i32) * {mask} }} }}"
        )
    base = key if key in MATH else key.removesuffix("f")
    if base in MATH and len(args) == (2 if base in ("pow", "atan2", "hypot", "fmod") else 1):
        left = ctx.val(args[0])
        right = ctx.val(args[1]) if len(args) == 2 else ""
        if base == "fmod":
            return f"({left} % {right})"
        return f"({left}).{MATH[base]}({right})"
    fail(
        n,
        f"no safe implementation for {key}; include its definition with --project or port the call",
    )


def search(ctx, n, key, args):
    """A search produces an offset in the original allocation, including its prefix."""
    source = args[0]
    # Discard only the implicit const added by the library parameter itself.
    if source.get("kind") == "ImplicitCastExpr" and source.get("castKind") in ("NoOp", "BitCast"):
        source = source["inner"][0]
    p = ctx.ptr(source)
    if p.scalar or p.item.tag not in ("i8", "u8"):
        fail(n, f"{key} needs a byte slice")
    p.check_capture()
    start = f"let c_start = {p.index}; let c_bytes = &({p.base})[c_start..]; "
    if key != "memchr":
        ctx.program.helper("strlen")
    if key == "strstr":
        start += (
            f"let c_pattern = {ctx.read_buffer(args[1])}; let c_pat = &c_pattern[..c_strlen(c_pattern)]; "
            "let c_text = &c_bytes[..c_strlen(c_bytes)]; "
        )
        found = (
            "if c_pat.is_empty() { Some(0usize) } else { "
            "c_text.windows(c_pat.len()).position(|w| w == c_pat) }"
        )
    else:
        start += f"let c_byte = ({ctx.val(args[1])}) as {p.item.rust}; "
        span = f"..({ctx.val(args[2])}) as usize" if key == "memchr" else "..=c_strlen(c_bytes)"
        method = "rposition" if key == "strrchr" else "position"
        found = f"c_bytes[{span}].iter().{method}(|&x| x == c_byte)"
    return replace(p, position=f"{{ {start} ({found}).map(|i| c_start + i) }}")
