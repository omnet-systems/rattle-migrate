"""Safe Rust-dialect expressions for promoted C scalars and bounded cursors."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .c import Rejected
from .integers import checked_shift
from .model import Type, fail


def literal_bytes(node):
    """Decode Clang's escaped byte spelling, without interpreting source as Python."""
    text = node.get("value", "")
    if not text.startswith('"') or not text.endswith('"'):
        fail(node, "expected narrow string literal")
    escaped = {
        r"\n": 10,
        r"\r": 13,
        r"\t": 9,
        r"\b": 8,
        r"\v": 11,
        r"\f": 12,
        r"\a": 7,
        r"\\": 92,
        r"\"": 34,
        r"\'": 39,
        r"\?": 63,
        r"\e": 27,
    }
    out = bytearray()
    for part in re.findall(r"\\(?:[0-7]{1,3}|x[0-9a-fA-F]+|.)|[^\\]", text[1:-1]):
        if part in escaped:
            out.append(escaped[part])
        elif part.startswith("\\x"):
            out.append(int(part[2:], 16))
        elif part.startswith("\\"):
            out.append(int(part[1:], 8))
        else:
            out.extend(part.encode("utf8"))
    return bytes(out)


def string_array(node, t):
    data = (literal_bytes(node) + b"\0")[: t.length]
    if t.item.tag not in ("i8", "u8"):
        fail(node, "non-byte character array")
    values = [str(x - 256 if x >= 128 and t.item.tag == "i8" else x) + t.item.tag for x in data]
    if len(values) < t.length:
        return (
            f"{{ let mut c_text = [0{t.item.tag}; {t.length}]; "
            f"c_text[..{len(values)}].copy_from_slice(&[{', '.join(values)}]); c_text }}"
        )
    return "[" + ", ".join(values) + "]"


@dataclass(frozen=True)
class Pointer:
    """Storage never lives in an integer. Only offsets within one root are copied.

    A missing position expression means the beginning. A dynamic position has
    type Option<usize>, where None represents a C null pointer.
    """

    base: str
    item: Type
    position: str = ""
    scalar: bool = False
    row: bool = False
    node: bool = False
    carried: bool = False

    def check_capture(self):
        # A persistent cursor may name only stable storage, never a deferred
        # subscript or a temporary computed again on the next dereference.
        if self.base and not re.fullmatch(
            r"(?:[a-zA-Z_]\w*|\[-?\d+i8(?:, -?\d+i8)*\])"
            r"(?:(?:\.\w+)|(?:\[(?:0(?:usize)?|c_row_\d+)\]))*",
            self.base.replace("(", "").replace(")", ""),
        ):
            raise Rejected("pointer depends on a changing subobject; capture its index first")

    @property
    def option(self):
        if self.position == "None":
            return "None::<CNodeId>" if self.node else "None::<usize>"
        return self.position or "Some(0usize)"

    @property
    def index(self):
        return f'{receiver(self.position)}.expect("null C pointer")' if self.position else "0"

    @property
    def length(self):
        return "1usize" if self.scalar else f"{receiver(self.base)}.len()"

    def shifted(self, offset, op="+"):
        if self.node:
            raise Rejected("arithmetic on individual heap nodes")
        if self.row:
            raise Rejected("cursor arithmetic across independently owned rows")
        delta = f"({offset} as i128)"
        value = (
            f"{{ let c_next = ({self.index} as i128) {op} {delta}; "
            f'assert!(c_next >= 0 && c_next <= {self.length} as i128, "C cursor outside buffer"); '
            "Some(c_next as usize) }"
        )
        return replace(self, position=value)

    def element(self, offset=None):
        if not self.base:
            raise Rejected("null pointer without a storage origin")
        if self.item.tag == "()":
            raise Rejected("cannot dereference an opaque context")
        if self.node:
            if offset is not None:
                raise Rejected("array indexing on a single heap node")
            return f"(*{{ let c_id = {self.option}; {self.base}.get_mut(c_id) }})"
        if self.row:
            index = f"({offset}) as usize" if offset else "0usize"
            return f"{self.base}[{index}]"
        if self.scalar:
            if self.position or offset:
                index = self.shifted(offset).index if offset else self.index
                if self.item.const:
                    return f"std::slice::from_ref(&{self.base})[{index}]"
                return f"std::slice::from_mut(&mut {self.base})[{index}]"
            return self.base
        if offset is None:
            index = self.index
        elif not self.position:
            index = as_index(offset)
        else:
            index = self.shifted(offset).index
        if not self.item.const and re.search(r"(?<!\w)" + re.escape(self.base) + r"(?!\w)", index):
            # Resolve expressions such as a[a[i]] before borrowing a for mutation.
            return f"(*{{ let c_index = {index}; &mut {self.base}[c_index] }})"
        return f"{self.base}[{index}]"

    def borrow(self, mutable=False, optional=False):
        if self.node:
            raise Rejected("a node handle cannot escape as a slice")
        if not self.base:
            if self.carried:
                raise Rejected("loop-carried cursor has no proven storage origin")
            if optional:
                return "None" if self.position == "None" else f"{{ let _ = {self.option}; None }}"
            raise Rejected("null passed to a non-null slice")
        if mutable and self.item.const:
            raise Rejected("mutable borrow of const storage")
        op = "&mut " if mutable else "&"
        base = self.base
        if self.scalar:
            method = "from_mut" if mutable else "from_ref"
            base = f"std::slice::{method}({op}{base})"
        if optional and self.position:
            return (
                f"match {self.option} {{ Some(c_start) => Some({op}({base})[c_start..]), "
                "None => None }"
            )
        if self.position:
            value = f"{{ let c_pos = {self.index}; {op}({base})[c_pos..] }}"
        elif self.scalar:
            value = base
        else:
            value = f"{op}{receiver(base)}[..]"
        return f"Some({value})" if optional else value


def receiver(code):
    """Group complex expressions before a field, method or subscript."""
    if re.fullmatch(r"[a-zA-Z_]\w*(?:\.\w+|\[\d+\])*", code):
        return code
    return f"({code})"


def as_index(code):
    literal = re.fullmatch(r"(\d+)[iu]\d+", code)
    return literal[1] if literal else f"{receiver(code)} as usize"


def scalar(code):
    if isinstance(code, Pointer):
        raise Rejected("pointer used as an integer")
    return code


def truth(code, t):
    if isinstance(code, Pointer):
        return f"({code.option}).is_some()"
    if t.tag == "callback":
        return f"({code}).is_some()"
    if t.tag == "bool":
        return code
    if not t.numeric:
        raise Rejected(f"{t.tag} cannot be used as a condition")
    return f"({code} != {'0.0' if t.floating else '0'})"


def cast(code, source, target):
    if target.tag == "()":
        if isinstance(code, Pointer):
            code = code.option
        return f"{{ let _ = {code}; }}"
    if target.tag == "bool":
        return truth(code, source)
    if isinstance(code, Pointer):
        if not code.base and target.tag == "ptr":
            return replace(code, item=target.item)
        if code.item.tag == "()" and target.tag == "ptr" and target.item.tag == "u8":
            # Opaque inputs already use byte slices. A typed context or a
            # wider backing array must not acquire a byte view this way.
            code = replace(code, item=Type("u8", const=code.item.const))
        if target.tag != "ptr" or (
            target.item.tag != "()" and target.item.plain() != code.item.plain()
        ):
            raise Rejected("pointer reinterpretation requires review")
        if target.item.tag != "()" and code.item.const and not target.item.const:
            raise Rejected("pointer conversion would discard const")
        if target.item.const:
            return replace(code, item=replace(code.item, const=True))
        return code
    if source.plain() == target.plain():
        return code
    if not source.numeric or not target.numeric:
        raise Rejected(f"cannot convert {source.tag} to {target.tag}")
    if source.tag == "bool" and target.floating:
        code = f"({code} as i32)"
    if source.floating and not target.floating:
        bits = int(target.tag[1:])
        limit = 1 << (bits - (target.tag[0] == "i"))
        low = -limit if target.tag[0] == "i" else 0
        return (
            f"{{ let c_value = ({code}).trunc(); "
            f'assert!(c_value >= {low}.0 && c_value < {limit}.0, "C float cast out of range"); '
            f"c_value as {target.tag} }}"
        )
    return f"({code} as {target.rust})"


def arithmetic(op, left, right, t):
    scalar(left)
    scalar(right)
    methods = {"+": "add", "-": "sub", "*": "mul"}
    if op in methods and not t.floating:
        method = methods[op]
        if t.tag.startswith("u"):
            return f"{receiver(left)}.wrapping_{method}({right})"
        return f'{receiver(left)}.checked_{method}({right}).expect("signed C overflow")'
    if op in ("<<", ">>"):
        return checked_shift(op, left, right, t.tag)
    if op not in {"+", "-", "*", "/", "%", "&", "|", "^"}:
        raise Rejected(f"unsupported operator {op}")
    return f"({left} {op} {right})"
