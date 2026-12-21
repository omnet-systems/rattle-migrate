"""Byte-preserving output with explicit argument evaluation before the first write."""

import re

from .model import fail, ref, strip
from .values import literal_bytes

FORMAT = re.compile(r"%([-+0#]*)(\d*)(?:\.(\d+|\*))?(hh|ll|[hlztj])?([diuoxXfcs%])")


def stream(n, arg):
    which = ref(arg).get("name")
    if which not in ("stdout", "stderr"):
        fail(n, "output stream must be stdout or stderr")
    return "true" if which == "stderr" else "false"


def quoted(s):
    return (
        '"'
        + "".join(
            {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}.get(
                ch, ch if " " <= ch <= "~" else f"\\u{{{ord(ch):x}}}"
            )
            for ch in s
        )
        + '"'
    )


def formatted(ctx, n, args, buffer=False, errors="false"):
    fmt_node = strip(args[0])
    if fmt_node.get("kind") != "StringLiteral":
        fail(n, "printf needs a literal format")
    try:
        fmt = literal_bytes(fmt_node).split(b"\0")[0].decode("utf8")
    except UnicodeError:
        fail(n, "non-UTF8 format string")
    values = []
    scalar_args = []
    string_args = []
    lines = []
    pieces = ""
    index = 1

    def argument():
        nonlocal index
        if index >= len(args):
            fail(n, "printf argument missing")
        index += 1
        return args[index - 1]

    def evaluate(node, string=False):
        var = ctx.fresh("print")
        if string:
            string_args.append(f"let {var} = {ctx.read_buffer(node)};")
        else:
            scalar_args.append(f"let {var} = {ctx.val(node)};")
        return var

    def flush():
        nonlocal pieces, values
        if pieces:
            params = ", ".join([quoted(pieces), *values])
            if buffer:
                lines.append(f"c_bytes.extend_from_slice(format!({params}).as_bytes());")
            else:
                macro = "eprint" if errors == "true" else "print"
                lines.append(f"{macro}!({params});")
        pieces = ""
        values = []

    pos = 0
    while pos < len(fmt):
        if fmt[pos] != "%":
            pieces += fmt[pos] * 2 if fmt[pos] in "{}" else fmt[pos]
            pos += 1
            continue
        m = FORMAT.match(fmt, pos)
        if not m:
            fail(n, "unsupported printf format near " + repr(fmt[pos : pos + 8]))
        pos = m.end()
        flags, width, precision, length, conversion = m.groups()
        if conversion == "%" and m[0] == "%%":
            pieces += "%"
            continue
        if int(width or "0") > 65535 or precision != "*" and int(precision or "0") > 65535:
            fail(n, "printf width or precision too large")
        if conversion in "sc":
            if flags or width or length or conversion == "c" and precision is not None:
                fail(n, "unsupported character or string width or flags")
            flush()
            if conversion == "s":
                ctx.program.helper("strlen")
                ctx.program.helper("text")
                if precision == "*":
                    size = evaluate(argument())
                    limit = f"usize::try_from({size}).unwrap_or(usize::MAX)"
                else:
                    limit = "usize::MAX" if precision is None else f"{int(precision)}usize"
                data = f"c_text_bytes({evaluate(argument(), True)}, {limit})"
            else:
                data = f"[{evaluate(argument())} as u8]"
            if buffer:
                lines.append(f"c_bytes.extend_from_slice(&{data});")
            else:
                ctx.program.helper("write")
                lines.append(f"c_write(&{data}, {errors});")
            continue
        if (
            conversion == "%"
            or precision == "*"
            or precision is not None
            and conversion != "f"
            or "#" in flags
        ):
            fail(n, "unsupported printf conversion " + m[0])
        v = evaluate(argument())
        if conversion != "f":
            bits = {"hh": 8, "h": 16, None: 32}.get(length, 64)
            v = f"({v} as {'i' if conversion in 'di' else 'u'}{bits})"
        spec = ("<" if "-" in flags else "") + ("+" if "+" in flags else "")
        if "0" in flags and "-" not in flags:
            spec += "0"
        spec += width
        if conversion == "f":
            spec += "." + (precision or "6")
        elif conversion in "oxX":
            spec += conversion
        pieces += ("{:" + spec + "}") if spec else "{}"
        values.append(v)
    if index != len(args):
        fail(n, "unused printf arguments may have side effects")
    flush()
    if buffer:
        lines = ["let mut c_bytes: Vec<u8> = Vec::new();", *lines, "c_bytes"]
    return "{ " + " ".join(scalar_args + string_args + lines) + " }"
