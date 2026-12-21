"""C frontend for the x86-64 Linux data model. Each file is isolated."""

import re
from dataclasses import dataclass
from textwrap import indent

from pycparser import c_ast as a
from pycparser import c_parser

from .integers import checked_shift

language = "c"
extensions = {".c", ".h"}


class Rejected(Exception):
    pass


def reject(n, why):
    raise Rejected(f"line {n.coord.line if n.coord else '?'}: {why}")


TYPES = {"void": "()", "char": "i8", "size_t": "u64", "ptrdiff_t": "i64"}
for bits, base in [
    (8, "char"),
    (16, "short"),
    (32, "int"),
    (64, "long"),
    (64, "long long"),
]:
    for sign, prefix in [("signed", "i"), ("unsigned", "u")]:
        t = prefix + str(bits)
        TYPES[("u" if prefix == "u" else "") + "int" + str(bits) + "_t"] = t
        for suffix in ["", " int"] if base in ("short", "long", "long long") else [""]:
            TYPES[f"{sign} {base}{suffix}"] = t
            if sign == "signed":
                TYPES[base + suffix] = t
TYPES.update(unsigned="u32", signed="i32")
PRELUDE = " ".join(f"typedef int {k};" for k in TYPES if k.endswith("_t"))
KEYWORDS = set(
    "as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while yield try abstract become box do final macro override priv typeof unsized virtual gen ghost requires ensures _".split()
)


def name(s):
    return "c_" + s if s in KEYWORDS or s.startswith("c_") else s


def clean(text):
    if "\\\n" in text:
        raise Rejected("line continuation needs preprocessing")
    pattern = r"""(?s:/\*.*?\*/)|//[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' """
    text = re.sub(
        pattern.strip(),
        lambda m: " " + "\n" * m[0].count("\n") if m[0].startswith("/") else m[0],
        text,
    )
    lines = text.splitlines()
    active = [i for i, line in enumerate(lines) if line.strip()]
    if len(active) >= 3:
        i, j, k = active[0], active[1], active[-1]
        guard = re.fullmatch(r"#\s*ifndef\s+(\w+)", lines[i].strip())
        if (
            guard
            and re.fullmatch(r"#\s*define\s+" + guard[1], lines[j].strip())
            and re.fullmatch(r"#\s*endif", lines[k].strip())
        ):
            lines[i] = lines[j] = lines[k] = ""
    for i, line in enumerate(lines):
        if re.fullmatch(r"\s*#\s*(include\s*<(stdint|stddef|stdio)\.h>|pragma\s+once)\s*", line):
            lines[i] = ""
        elif line.lstrip().startswith("#"):
            raise Rejected(f"line {i + 1}: review preprocessor directive")
    return PRELUDE + " " + "\n".join(lines)


def scalar(node):
    if isinstance(node, a.TypeDecl) and isinstance(node.type, a.IdentifierType):
        key = " ".join(node.type.names)
        if key in TYPES and not set(node.quals) - {"const"}:
            return TYPES[key]
    reject(node, "unsupported type or qualifier")


def kind(n):
    if isinstance(n, a.PtrDecl):
        t = scalar(n.type)
        if t in ("()", "u8"):
            return "&[u8]"
        return ("&" if "const" in n.type.quals else "&mut ") + t
    return scalar(n)


def promote(t):
    return "i32" if t in ("i8", "u8", "i16", "u16") else t


def common(x, y):
    return max([promote(x), promote(y)], key=["i32", "u32", "i64", "u64"].index)


@dataclass
class Value:
    code: str
    t: str

    def cast(self, t):
        if t == self.t:
            return self
        if t not in TYPES.values() or self.t not in TYPES.values() or "()" in (t, self.t):
            raise Rejected(f"review conversion from {self.t} to {t}")
        if re.fullmatch(r"[0-9]+[iu][0-9]+", self.code):
            number = int(self.code[: -len(self.t)])
            if number < 1 << (int(t[1:]) - (t[0] == "i")):
                return Value(f"{number}{t}", t)
        return Value(f"({self.code} as {t})", t)

    def truth(self):
        if self.t not in TYPES.values() or self.t == "()":
            raise Rejected("non-integer condition")
        return f"({self.code} != 0)"


def binary(n, op, x, y):
    if op == "+" and x.t == "&[u8]" and y.t in TYPES.values() and y.t != "()":
        return Value(f"(&{x.code}[({y.code} as usize)..])", x.t)
    if op in ("&&", "||"):
        return Value(f"(({x.truth()} {op} {y.truth()}) as i32)", "i32")
    if any(v.t not in TYPES.values() or v.t == "()" for v in (x, y)):
        reject(n, "pointer operation")
    if op in ("<<", ">>"):
        x = x.cast(promote(x.t))
        if re.fullmatch(r"[0-9]+[iu]\d+", y.code):
            count = int(y.code[: -len(y.t)])
            width = int(x.t[1:])
            comparison = (
                isinstance(n, a.BinaryOp)
                and isinstance(n.left, a.BinaryOp)
                and n.left.op in ("==", "!=", "<", "<=", ">", ">=")
            )
            if count < width and (
                op == ">>" or x.t.startswith("u") or comparison and count < width - 1
            ):
                return Value(f"({x.code} {op} {y.code})", x.t)
        return Value(checked_shift(op, x.code, y.code, x.t), x.t)
    t = common(x.t, y.t)
    left, right = x.cast(t).code, y.cast(t).code
    if op in ("==", "!=", "<", ">", "<=", ">="):
        return Value(f"(({left} {op} {right}) as i32)", "i32")
    if op in ("+", "-", "*"):
        method = {"+": "add", "-": "sub", "*": "mul"}[op]
        if t.startswith("u"):
            return Value(f"({left}).wrapping_{method}({right})", t)
        return Value(f'({left}).checked_{method}({right}).expect("signed C overflow")', t)
    return Value(f"({left} {op} {right})", t)


def signature(fn):
    f = fn.decl.type
    args = f.args.params if f.args else []
    if len(args) == 1 and isinstance(args[0], a.Typename) and kind(args[0].type) == "()":
        args = []
    if any(not isinstance(p, a.Decl) or not p.name for p in args):
        reject(fn, "unnamed or variadic parameter")
    return kind(f.type), {p.name: kind(p.type) for p in args}


class Function:
    def __init__(self, fn, functions):
        self.functions = functions
        self.result, params = functions[fn.decl.name]
        self.types = params.copy()
        if self.result.startswith("&") and (
            self.result != "&[u8]" or list(params.values()).count(self.result) != 1
        ):
            reject(fn, "review pointer return lifetime")
        lifetime = self.result == "&[u8]"

        def display(t):
            return "&'a [u8]" if lifetime and t == "&[u8]" else t

        args = ", ".join(
            f"{'mut ' if not t.startswith('&') else ''}{name(k)}: {display(t)}"
            for k, t in params.items()
        )
        generic = "<'a>" if lifetime else ""
        self.code = (
            f"pub fn {name(fn.decl.name)}{generic}({args}) -> {display(self.result)} "
            + self.block(fn.body)
        )

        if fn.decl.name == "main":
            if self.result != "i32" or params:
                reject(fn, "only int main(void) is supported")
            if not fn.body.block_items or not isinstance(fn.body.block_items[-1], a.Return):
                self.code = self.code[:-1] + "    0i32\n}"

    def output(self, n):
        args = n.args.exprs if n.args else []
        if not args or not isinstance(args[0], a.Constant) or args[0].type != "string":
            reject(n, "need a literal format")
        literal = args[0].value
        if not re.fullmatch(r'"(?:[^"\\]|\\[nrt"\\])*"', literal) or not literal.isascii():
            reject(n, "unsupported string or escape")
        value = literal[1:-1].replace("{", "{{").replace("}", "}}")
        if n.name.name == "puts":
            if len(args) != 1:
                reject(n, "puts takes one argument")
            return 'println!("' + value + '");'
        values = []

        def slot(m):
            spec = m[0]
            if spec == "%%":
                return "%"
            if spec not in ("%d", "%i", "%u", "%x") or len(values) + 1 >= len(args):
                reject(n, "unsupported printf format")
            x = self.expr(args[len(values) + 1])
            t = "i32" if spec in ("%d", "%i") else "u32"
            if promote(x.t) != t:
                reject(n, "review format type")
            values.append(x.cast(t).code)
            return "{:x}" if spec == "%x" else "{}"

        fmt = re.sub("%.?", slot, value)
        if len(values) + 1 != len(args):
            reject(n, "extra printf arguments")
        return "print!(" + ", ".join(['"' + fmt + '"'] + values) + ");"

    def expr(self, n):
        if isinstance(n, a.ID):
            if n.name not in self.types:
                reject(n, f"unknown identifier {n.name}")
            return Value(name(n.name), self.types[n.name])
        if isinstance(n, a.Constant):
            m = re.fullmatch(r"(0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)([uUlL]*)", n.value)
            if not m:
                reject(n, "expected integer literal")
            v = int(m[1], 8 if m[1].startswith("0") and "x" not in m[1].lower() else 0)
            suffix = m[2].lower()
            unsigned = "u" in suffix
            if v >= 2**31 and m[1].startswith("0") and "l" not in suffix and v < 2**32:
                unsigned = True
            bits = 64 if "l" in suffix or v >= 2 ** (32 if unsigned else 31) else 32
            if v >= 2**63 and m[1].startswith("0"):
                unsigned = True
            if v >= 2 ** (bits if unsigned else bits - 1):
                reject(n, "literal out of range")
            t = ("u" if unsigned else "i") + str(bits)
            return Value(f"{v}{t}", t)
        if isinstance(n, a.Cast):
            return self.expr(n.expr).cast(kind(n.to_type.type))
        if isinstance(n, a.BinaryOp):
            return binary(n, n.op, self.expr(n.left), self.expr(n.right))
        if isinstance(n, a.UnaryOp):
            v = self.expr(n.expr)
            if n.op == "*" and v.t.startswith("&"):
                if v.t == "&[u8]":
                    return Value(f"{v.code}[0]", "u8")
                return Value(f"(*{v.code})", v.t.removeprefix("&").removeprefix("mut "))
            if n.op == "!":
                return Value(f"((!{v.truth()}) as i32)", "i32")
            if n.op in ("+", "-", "~") and v.t in TYPES.values() and v.t != "()":
                v = v.cast(promote(v.t))
                if n.op == "+":
                    return v
                if n.op == "-" and v.t.startswith("u"):
                    return Value(f"({v.code}).wrapping_neg()", v.t)
                if n.op == "-":
                    return Value(f'({v.code}).checked_neg().expect("signed C overflow")', v.t)
                return Value(f"(!{v.code})", v.t)
        if isinstance(n, a.ArrayRef):
            v, i = self.expr(n.name), self.expr(n.subscript)
            if (
                not (v.t.startswith("[") or v.t == "&[u8]")
                or i.t not in TYPES.values()
                or i.t == "()"
            ):
                reject(n, "review indexing")
            return Value(f"{v.code}[{i.code} as usize]", v.t.lstrip("&[").rstrip("]"))
        if isinstance(n, a.TernaryOp):
            x, y = self.expr(n.iftrue), self.expr(n.iffalse)
            if any(v.t not in TYPES.values() or v.t == "()" for v in (x, y)):
                reject(n, "non-integer conditional")
            t = common(x.t, y.t)
            return Value(
                f"(if {self.expr(n.cond).truth()} {{ {x.cast(t).code} }} else {{ {y.cast(t).code} }})",
                t,
            )
        if isinstance(n, a.FuncCall) and isinstance(n.name, a.ID) and n.name.name in self.functions:
            if n.name.name == "main":
                reject(n, "recursive entry point")
            result, params = self.functions[n.name.name]
            args = n.args.exprs if n.args else []
            if len(args) != len(params) or any(t.startswith("&") for t in params.values()):
                reject(n, "review call arguments")
            values = ", ".join(self.expr(arg).cast(t).code for arg, t in zip(args, params.values()))
            return Value(f"{name(n.name.name)}({values})", result)
        reject(n, f"unsupported expression {type(n).__name__}")

    def block(self, n, step=""):
        saved = self.types.copy()
        nodes = (n.block_items or []) if isinstance(n, a.Compound) else [n]
        body = "\n".join(self.statement(it, step) for it in nodes)
        self.types = saved
        return "{\n" + indent(body, "    ") + "\n}"

    def statement(self, n, step=""):
        if isinstance(n, a.Compound):
            return self.block(n, step)
        if isinstance(n, a.DeclList):
            return "\n".join(self.statement(d) for d in n.decls)
        if isinstance(n, a.Decl):
            if not n.name or n.name in self.types or n.name in self.functions:
                reject(n, "need distinct local names")
            if isinstance(n.type, a.ArrayDecl) and isinstance(n.init, a.InitList):
                if n.type.dim or "const" not in n.quals:
                    reject(n, "expected inferred-size const table")
                t = scalar(n.type.type)
                vals = ", ".join(self.expr(it).cast(t).code for it in n.init.exprs)
                self.types[n.name] = f"[{t}]"
                return f"let {name(n.name)} = [{vals}];"
            if n.storage:
                reject(n, "local storage duration")
            t = kind(n.type)
            if n.init is None and t in TYPES.values() and t != "()":
                self.types[n.name] = t
                return f"let mut {name(n.name)}: {t};"
            if n.init is None:
                reject(n, "need pointer initializer")
            v = self.expr(n.init).cast(t)
            if t.startswith("&") and t != "&[u8]":
                reject(n, "pointer alias")
            self.types[n.name] = t
            return f"let mut {name(n.name)}: {t} = {v.code};"
        if isinstance(n, a.Return):
            if n.expr is None and self.result == "()":
                return "return;"
            if n.expr is None:
                reject(n, "missing result")
            return f"return {self.expr(n.expr).cast(self.result).code};"
        if isinstance(n, a.If):
            code = f"if {self.expr(n.cond).truth()} " + self.block(n.iftrue, step)
            return code + (" else " + self.block(n.iffalse, step) if n.iffalse else "")
        if isinstance(n, a.While):
            return f"while {self.expr(n.cond).truth()} " + self.block(n.stmt)
        if isinstance(n, a.For):
            saved = self.types.copy()
            init = self.statement(n.init) if n.init else ""
            cond = self.expr(n.cond).truth() if n.cond else "true"
            advance = self.statement(n.next) if n.next else ""
            body = self.block(n.stmt, advance)
            self.types = saved
            return (
                "{\n"
                + indent(
                    f"{init}\nwhile {cond} {{\n" + indent(body + "\n" + advance, "    ") + "\n}",
                    "    ",
                )
                + "\n}"
            )
        if isinstance(n, a.Continue):
            return step + "\ncontinue;"
        if isinstance(n, a.Break):
            return "break;"
        if isinstance(n, a.EmptyStatement):
            return ""
        if isinstance(n, a.FuncCall):
            if (
                isinstance(n.name, a.ID)
                and n.name.name in ("printf", "puts")
                and n.name.name not in self.functions
            ):
                return self.output(n)
            return self.expr(n).code + ";"
        if (
            isinstance(n, a.Assignment)
            or isinstance(n, a.UnaryOp)
            and n.op in ("++", "--", "p++", "p--")
        ):
            if isinstance(n, a.Assignment):
                target, op, v = n.lvalue, n.op[:-1], self.expr(n.rvalue)
            else:
                target, op, v = n.expr, n.op[-1], Value("1i32", "i32")
            if not isinstance(target, a.ID) and not (
                isinstance(target, a.UnaryOp)
                and target.op == "*"
                and isinstance(target.expr, a.ID)
                and self.expr(target.expr).t.startswith("&mut ")
            ):
                reject(n, "review assignment target")
            x = self.expr(target)
            if x.t.startswith(("&", "[")):
                reject(n, "pointer or array mutation")
            if op:
                v = binary(n, op, x, v)
            return f"{x.code} = {v.cast(x.t).code};"
        reject(n, f"unsupported statement {type(n).__name__}")


def translate(text):
    try:
        tree = c_parser.CParser().parse(clean(text))
        fns = []
        for node in tree.ext[PRELUDE.count(";") :]:
            if isinstance(node, a.FuncDef):
                fns.append(node)
            elif isinstance(node, a.Decl) and isinstance(node.type, a.FuncDecl):
                continue
            else:
                reject(node, "review file-scope declaration")
        if any(f.param_decls for f in fns):
            raise Rejected("old-style parameter declarations require Clang")
        signatures = {f.decl.name: signature(f) for f in fns}
        if len(signatures) != len(fns):
            raise Rejected("duplicate function")
        body = "\n\n".join(Function(fn, signatures).code for fn in fns)
        if "main" in signatures:
            body = body.replace("pub fn main(", "pub fn c_entry(")

            body += "\n\nfn main() { std::process::exit(c_entry()); }"
        return body
    except (c_parser.ParseError, RecursionError) as error:
        raise Rejected(str(error)) from error
