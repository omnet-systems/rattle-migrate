"""C types and declarations shared by the safe Clang lowering passes."""

from __future__ import annotations

import re
from copy import copy
from dataclasses import dataclass, replace

from .c import TYPES, Rejected, name
from .clang import location


def children(node, kind=None):
    return [x for x in node.get("inner", []) if not kind or x.get("kind") == kind]


def walk(node):
    yield node
    for child in node.get("inner", []):
        yield from walk(child)


def has_side_effects(node):
    return any(
        x.get("kind") in ("CallExpr", "CompoundAssignOperator", "StmtExpr")
        or x.get("opcode") in ("++", "--", "=")
        for x in walk(node)
    )


def strip(node, kinds=("ParenExpr", "ImplicitCastExpr", "ConstantExpr")):
    while node.get("kind") in kinds:
        node = node["inner"][0]
    return node


def ident(s):
    if not re.fullmatch(r"[a-zA-Z_]\w*", s, re.ASCII):
        raise Rejected(f"unsupported identifier {s!r}")
    if s in {
        "std",
        "core",
        "alloc",
        "Some",
        "None",
        "Vec",
        "Option",
        "String",
        "Result",
        "Ok",
        "Err",
        "Copy",
        "Clone",
        "CState",
        "Default",
        "CNodes",
        "CSlot",
        "CNodeId",
        "CBufferResult",
        "bool",
        "char",
        "usize",
        "isize",
        *TYPES.values(),
        "f32",
        "f64",
    }:
        return "c_" + s
    return name(s)


def fail(node, why):
    line = location(node).get("line") or node.get("line")
    raise Rejected((f"line {line}: " if line else "") + why)


@dataclass(frozen=True)
class Type:
    tag: str
    item: Type | None = None
    length: int | str | None = None
    const: bool = False
    parameters: tuple[Type, ...] = ()

    @property
    def rust(self):
        if self.tag == "callback":
            from .callbacks import rust_type

            return rust_type(self)
        if self.tag == "ptr":
            if self.item.tag == "()":
                return "&[u8]" if self.item.const else "&mut [u8]"
            if self.item.tag == "ptr" and self.item.item.numeric:
                return f"&mut [Option<Vec<{self.item.item.rust}>>]"
            if self.item.tag in ("ptr", "()"):
                raise Rejected("pointer requires an explicit ownership and element type")
            return ("&" if self.item.const else "&mut ") + f"[{self.item.rust}]"
        if self.tag == "vla":
            if self.item.contains_pointer:
                raise Rejected("variable-length table of pointers needs explicit ownership")
            return f"Vec<{self.item.rust}>"
        if self.tag == "array":
            if self.contains_pointer:
                raise Rejected("array of pointers needs explicit ownership")
            return f"[{self.item.rust}; {self.length}]"
        return self.tag

    @property
    def contains_pointer(self):
        return (
            self.tag in ("ptr", "callback")
            or self.tag in ("array", "vla")
            and self.item.contains_pointer
        )

    @property
    def numeric(self):
        return self.tag in SCALARS

    @property
    def floating(self):
        return self.tag in ("f32", "f64")

    def plain(self):
        return replace(self, const=False) if self.const else self


INT = Type("i32")
BOOL = Type("bool")
VOID = Type("()")
SCALARS = {"bool", "f32", "f64", "i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64"}
# Resolve typedefs from the actual headers. The host target is Linux LP64.
BASIC = {k: v for k, v in TYPES.items() if not k.endswith("_t")}
BASIC.update({"_Bool": "bool", "bool": "bool", "float": "f32", "double": "f64"})


def enum_value(node):
    for entry in walk(node):
        if entry.get("kind") == "ConstantExpr" and "value" in entry:
            return int(entry["value"])
    fail(node, "cannot evaluate enum initializer")


class Types:
    def __init__(self, nodes, *, selected=False):
        self.selected = selected
        self.used_records = set()
        self.aliases = {}
        self.records = {}
        self.enums = {}
        self.constants = {}
        self.tags = {}
        for n in nodes:
            if n["kind"] == "TypedefDecl":
                self.aliases[n["name"]] = n["type"]["qualType"]
                for child in children(n):
                    decl = child.get("ownedTagDecl")
                    if decl and not decl.get("name"):
                        self.tags[decl["id"]] = n["name"]
        for n in nodes:
            if n.get("local"):
                self.declare(n)
        self.linked = set()
        for tag, record in self.records.items():
            for field in children(record, "FieldDecl"):
                try:
                    t = self.of(field)
                except Rejected:
                    continue
                if t.tag == "ptr" and t.item.tag == tag:
                    self.linked.add(tag)
        self.used_records.clear()

    def is_node(self, t):
        return t.tag == "ptr" and t.item.tag in self.linked

    def scope(self):
        # Typedefs and enum tags can shadow an outer tag. Declaration IDs are
        # unique, but Clang also spells aliases by name in qualified types.
        local = copy(self)
        local.aliases = self.aliases.copy()
        local.enums = self.enums.copy()
        local.constants = self.constants.copy()
        return local

    def declare(self, n):
        kind = n["kind"]
        tag = n.get("name") or self.tags.get(n["id"])
        if kind == "RecordDecl" and n.get("completeDefinition"):
            if not tag:
                if self.selected:
                    return
                fail(n, "anonymous record needs a safe representation")
            self.records[ident(tag)] = n
        elif kind == "EnumDecl":
            value = -1
            values = []
            for case in children(n, "EnumConstantDecl"):
                if children(case):
                    value = enum_value(case)
                else:
                    value += 1
                self.constants[case["id"]] = value
                values.append(value)
            if tag and values:
                signed = min(values) < 0
                bits = (
                    32
                    if min(values) >= -(2**31) and max(values) < 2 ** (31 if signed else 32)
                    else 64
                )
                self.enums[tag] = ("i" if signed else "u") + str(bits)
        elif kind == "TypedefDecl" and not n.get("local"):
            self.aliases[n["name"]] = n["type"]["qualType"]

    def of(self, n):
        return self.parse(n["type"]["qualType"])

    def parse(self, spelling, depth=0):
        if depth > 30:
            raise Rejected(f"recursive type {spelling}")
        s = re.sub(r"\b(__restrict|restrict|__restrict__)\b", "", spelling).strip()
        if re.search(r"\b(volatile|_Atomic)\b", s):
            raise Rejected(f"{spelling} requires explicit synchronization or device semantics")
        callback = re.fullmatch(r"(.+?)\(\*\)\(([^()]*)\)", s)
        if callback:
            result = self.parse(callback[1], depth + 1)
            if not callback[2] or "..." in callback[2]:
                raise Rejected("variadic or unspecified callback signature")
            params = (
                ()
                if callback[2] == "void"
                else tuple(self.parse(part, depth + 1) for part in callback[2].split(","))
            )
            return Type("callback", result, parameters=params)
        indirect = re.fullmatch(r"(.+)\(\*\)((?:\[[^\[\]]+\])+)", s)
        if indirect:
            return Type("ptr", self.parse(indirect[1] + indirect[2], depth + 1))
        if "[" in s:
            base, dims = s.split("[", 1)
            if "(" in base or not re.fullmatch(r"[\w *+-]+\](?:\[[\w *+-]+\])*", dims, re.ASCII):
                raise Rejected(f"nonconstant or indirect array {spelling}")
            t = self.parse(base, depth + 1)
            for dim in reversed(dims[:-1].split("][")):
                if dim.isdigit() and t.tag != "vla":
                    t = Type("array", t, int(dim))
                else:
                    t = Type("vla", t, dim)
            return t
        s = re.sub(r"\*const\b", "* const", s)
        const = s.endswith(" const")
        s = s.removesuffix(" const").rstrip()
        if s.endswith("*"):
            return Type("ptr", self.parse(s[:-1], depth + 1), const=const)
        const = const or s.startswith("const ")
        s = s.removeprefix("const ").strip()
        if s in BASIC:
            t = Type(BASIC[s])
        elif s.startswith("struct ") and s[7:] in self.record_names():
            t = Type(ident(s[7:]))
        elif s.startswith("enum ") and s[5:] in self.enums:
            t = Type(self.enums[s[5:]])
        elif s in self.aliases and self.aliases[s] != s:
            t = self.parse(self.aliases[s], depth + 1)
        elif s in self.enums:
            t = Type(self.enums[s])
        elif s in self.record_names():
            t = Type(ident(s))
        else:
            raise Rejected(f"unsupported C type {spelling}")
        if t.tag in self.records:
            self.used_records.add(t.tag)
        return replace(t, const=True) if const else t

    def record_names(self):
        return (n.get("name") or self.tags[n["id"]] for n in self.records.values())

    def fields(self, t):
        node = self.records[t.tag]
        if node.get("tagUsed") != "struct":
            fail(node, "union needs a safe representation")
        if any(
            a["kind"] in ("PackedAttr", "MaxFieldAlignmentAttr", "AlignedAttr")
            or a.get("isBitfield")
            or a["kind"] == "FieldDecl"
            and not a.get("name")
            for a in children(node)
        ):
            fail(node, "non-standard layout or bit field")
        fields = []
        for field in children(node, "FieldDecl"):
            ty = self.of(field)
            if self.is_node(ty):
                ty = Type("CNodeId")
            fields.append((ident(field["name"]), ty))
        if any(ty.contains_pointer for _, ty in fields):
            raise Rejected(f"{t.tag} stores a pointer; choose ownership and lifetime for the field")
        return fields

    def zero(self, t):
        if t.tag == "CNodeId":
            return "CNodeId(0)"
        if t.tag == "array":
            return f"[{self.zero(t.item)}; {t.length}]"
        if t.tag in self.records:
            values = ", ".join(f"{k}: {self.zero(field)}" for k, field in self.fields(t))
            return f"{t.tag} {{ {values} }}"
        if not t.numeric:
            raise Rejected(f"no default value for {t.tag}")
        return "false" if t == BOOL or t.tag == "bool" else ("0.0" if t.floating else "0") + t.tag


@dataclass(frozen=True)
class Signature:
    result: Type
    params: tuple[Type, ...]
    nullable: frozenset[int]
    origin: int | None = None
    storage: str = ""
    readonly: frozenset[int] = frozenset()
    consumes: int | None = None

    def borrow_type(self, index):
        original = self.params[index]
        if index in self.readonly:
            return replace(original, item=replace(original.item, const=True))
        return original


@dataclass(frozen=True)
class CursorGroup:
    """One backing slice and the positions passed by value or by reference."""

    slots: tuple[int, ...]
    indirect: frozenset[int]

    def parameter(self, signature, index):
        t = signature.borrow_type(index)
        return t.item if index in self.indirect else t

    def backing(self, signature):
        return next(
            (i for i in self.slots if not self.parameter(signature, i).item.const), self.slots[0]
        )


def ref(node):
    return strip(node).get("referencedDecl", {})


def is_null(node):
    while node.get("kind") in ("ParenExpr", "CStyleCastExpr", "ImplicitCastExpr"):
        if node.get("castKind") == "NullToPointer":
            return True
        node = node["inner"][0]
    return False


def tested_pointers(n):
    op = n.get("opcode")
    kind = n.get("kind")
    parts = children(n)
    if op in ("&&", "||") or op in ("==", "!=") and any(is_null(x) for x in parts):
        return parts
    if kind == "ForStmt":
        return parts[2:3]
    if kind == "DoStmt":
        return parts[-1:]
    if (
        kind in ("IfStmt", "WhileStmt", "ConditionalOperator")
        or op == "!"
        or n.get("castKind") == "PointerToBoolean"
    ):
        return parts[:1]
    return []


def string_result(node):
    if is_null(node):
        return True
    value = strip(node)
    if value.get("kind") == "ConditionalOperator":
        return all(string_result(x) for x in children(value)[1:])
    return value.get("kind") == "StringLiteral"


def return_storage(node, globals_, matching):
    """Classify direct buffer returns and any single borrowed origin."""
    owners = set()
    sources = set()
    for x in walk(node):
        if x.get("kind") == "VarDecl" and x.get("init"):
            key, rhs = x["id"], x["inner"][0]
        elif x.get("opcode") == "=":
            key, rhs = ref(x["inner"][0]).get("id"), x["inner"][1]
        elif x.get("kind") == "ReturnStmt" and children(x):
            expr = x["inner"][0]
            if not is_null(expr):
                sources.add(ref(expr).get("id"))
            continue
        else:
            continue
        rhs = strip(rhs, ("ParenExpr", "ImplicitCastExpr", "CStyleCastExpr"))
        if (
            key
            and rhs.get("kind") == "CallExpr"
            and ref(rhs["inner"][0]).get("name") in ("malloc", "calloc", "realloc")
        ):
            owners.add(key)
    if sources and sources.issubset(owners):
        return "owned", None
    other = sources - owners
    if sources & owners and len(other) == 1 and next(iter(other)) in matching:
        return "mixed", matching[next(iter(other))]
    if len(sources) == 1 and next(iter(sources)) in globals_:
        return "c_state." + globals_[next(iter(sources))], None
    return "", None


def consumed_parameter(types, node, params, ids):
    """Only a final unconditional free of an unchanged parameter transfers it."""
    body = children(node, "CompoundStmt")[0]
    lines = children(body)
    if not lines or lines[-1].get("kind") != "CallExpr":
        return None
    call, *args = children(lines[-1])
    if ref(call).get("name") != "free" or len(args) != 1:
        return None
    key = ref(args[0]).get("id")
    if key not in ids:
        return None
    i = ids[key]
    if types.is_node(params[i]) or params[i].item.tag in ("ptr", "()"):
        return None
    for part in walk(body):
        if part.get("kind") in ("ReturnStmt", "GotoStmt"):
            return None
        if (
            part.get("opcode") in ("=", "&", "++", "--")
            or part.get("kind") == "CompoundAssignOperator"
        ) and ref(children(part)[0]).get("id") == key:
            return None
    return i


def signature(types, node, globals_, *, system_free=True):
    if node.get("variadic"):
        fail(node, "variadic definition")
    result = types.parse(node["type"]["qualType"].split("(", 1)[0])
    args = children(node, "ParmVarDecl")
    params = tuple(types.of(arg) for arg in args)
    nullable = set()
    ids = {arg["id"]: i for i, arg in enumerate(args) if params[i].tag == "ptr"}
    if ids:
        for n in walk(node):
            for part in tested_pointers(n):
                key = ref(part).get("id")
                if key in ids:
                    nullable.add(ids[key])
    storage, origin = "", None
    if result.tag == "ptr":
        matching = {k: i for k, i in ids.items() if params[i].item.plain() == result.item.plain()}
        storage, origin = return_storage(node, globals_, matching)
    if types.is_node(result):
        storage, origin = "node", None
    if result.tag == "ptr" and not storage and result.item.tag == "i8":
        returns = [
            x["inner"][0] for x in walk(node) if x.get("kind") == "ReturnStmt" and children(x)
        ]
        if (
            returns
            and all(string_result(x) for x in returns)
            and any(not is_null(x) for x in returns)
        ):
            storage = "literal"
    if result.tag == "ptr" and not storage:
        matches = list(matching.values())
        # Some functions consume two cursors but return only one of them.
        # Infer the origin from every non-null direct return, including a
        # qualifier-only cast. The body pass checks each actual return again.
        if len(matches) > 1:
            direct = {
                ref(strip(x["inner"][0], ("ParenExpr", "ImplicitCastExpr", "CStyleCastExpr"))).get(
                    "id"
                )
                for x in walk(node)
                if x.get("kind") == "ReturnStmt" and children(x) and not is_null(x["inner"][0])
            }
            if len(direct) == 1 and next(iter(direct)) in ids:
                matches = [i for i in matches if i == ids[next(iter(direct))]]
        if len(matches) != 1:
            fail(node, "pointer return must borrow from one identifiable parameter")
        origin = matches[0]
    consumes = None
    if system_free and ids and result.tag == "()":
        consumes = consumed_parameter(types, node, params, ids)
        if consumes is not None:
            nullable.add(consumes)
    return Signature(result, params, frozenset(nullable), origin, storage, consumes=consumes)


def rebind_sites(body):
    """Find whole-statement assignments whose later uses have one known root.

    All remaining uses must be in one block. The local must be declared there, or
    overwritten on every entrance before any read. A loop can then execute
    this block again without carrying an ambiguous origin over its back edge.
    """
    uses = {}
    for n in walk(body):
        obj = n.get("referencedDecl", {})
        if obj.get("kind") == "VarDecl":
            uses.setdefault(obj["id"], set()).add(n["id"])
    # An outermost loop can start a new lifetime after earlier uses. Its
    # condition and increment must not refer to the cursor and no later
    # statement may observe it if the loop runs zero times.
    earlier = {}
    seen = set()
    for statement in children(body):
        kind = statement.get("kind")
        if kind in ("ForStmt", "WhileStmt", "DoStmt"):
            loop = children(statement)[0 if kind == "DoStmt" else -1]
            if loop.get("kind") == "CompoundStmt":
                earlier[loop["id"]] = seen.copy()
        seen.update(n["id"] for n in walk(statement) if n.get("kind") == "DeclRefExpr")
    safe = set()
    for block in walk(body):
        if block.get("kind") != "CompoundStmt":
            continue
        statements = children(block)
        # A direct assignment can be bypassed by a forward jump or switch.
        # Retain a single backing store throughout such control flow.
        if any(x.get("kind") in ("LabelStmt", "CaseStmt", "DefaultStmt") for x in statements):
            continue
        writes = {}
        for x in statements:
            if x.get("opcode") == "=":
                key = ref(x["inner"][0]).get("id")
                if key in uses:
                    writes.setdefault(key, []).append(x)
        if not writes:
            continue
        locations = {
            n["id"]: index
            for index, x in enumerate(statements)
            for n in walk(x)
            if n.get("kind") == "DeclRefExpr"
        }
        declared = {d["id"] for s in statements if s.get("kind") == "DeclStmt" for d in children(s)}
        for key, assignments in writes.items():
            remaining = uses[key] - earlier.get(block["id"], set())
            if not remaining.issubset(locations):
                continue
            if key not in declared:
                first = statements[min(locations[x] for x in remaining)]
                if first is not assignments[0] or any(
                    n.get("referencedDecl", {}).get("id") == key for n in walk(first["inner"][1])
                ):
                    continue
            safe.update(x["id"] for x in assignments)
    return safe
