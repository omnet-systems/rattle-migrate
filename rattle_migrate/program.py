"""Collect definitions before translating bodies, with C file-local linkage."""

from dataclasses import dataclass, field, replace
from pathlib import Path

from . import callbacks, nodes
from .c import Rejected
from .model import INT, Type, Types, children, fail, ident, is_null, ref, signature, strip, walk


@dataclass
class Unit:
    path: str
    types: Types
    local: list
    prefix: str
    internal: set = field(default_factory=set)
    globals: dict = field(default_factory=dict)

    def symbol(self, key):
        if key == "main":
            return "c_entry"
        return (self.prefix if key in self.internal else "") + ident(key)


def read_only_arguments(args, sig, literals):
    """Require a shared borrow for literals and potentially identical rows.

    This is a constraint on the callee, not a claim that it makes no writes.
    A conflicting write must still fail lowering or the borrow check.
    """
    rows = {}
    frozen = set()
    for i, (arg, t) in enumerate(zip(args, sig.params)):
        if t.tag != "ptr" or t.item.const:
            continue
        value = strip(arg)
        if value.get("kind") == "StringLiteral" or ref(value).get("id") in literals:
            frozen.add(i)
        elif value.get("kind") == "ArraySubscriptExpr" and t.item.numeric:
            table = ref(children(value)[0]).get("id")
            if table:
                rows.setdefault(table, []).append(i)
    for slots in rows.values():
        if len(slots) > 1:
            frozen.update(slots)
    return frozen


class Program:
    def __init__(self, options):
        self.options = options
        self.units = []
        self.functions = {}
        self.signatures = {}
        self.context_types = {}
        self.comparisons = {}
        self.globals = {}
        self.stateful = set()
        self.shared_calls = {}
        self.required = {}
        self.records = {}
        self.pools = set()
        self.helpers = {}
        self.random = False
        self.warnings = []
        self.repairs = []

    def helper(self, key):
        self.helpers[key] = (
            (Path(__file__).with_name("runtime") / (key + ".rt")).read_text(encoding="utf8").strip()
        )

    def warn(self, message, repair=False):
        if repair and self.options.strict:
            raise Rejected(message)
        items = self.repairs if repair else self.warnings
        if message not in items:
            items.append(message)

    def add(self, path, nodes, diagnostics):
        for d in diagnostics:
            if "-Wunsequenced" in d:
                raise Rejected(d)
            self.warn(d, repair=True)
        local = [n for n in nodes if n.get("local")]
        prefix = f"c_unit{len(self.units)}_" if self.options.project else ""
        u = Unit(path, Types(nodes, selected=bool(self.options.functions)), local, prefix)
        self.units.append(u)
        for n in local:
            if n.get("storageClass") == "static" and n.get("name"):
                u.internal.add(n["name"])
        for n in local:
            if n["kind"] == "FunctionDecl" and children(n, "CompoundStmt"):
                key = u.symbol(n["name"])
                if key in self.functions:
                    fail(n, f"duplicate definition of {n['name']}")
                self.functions[key] = (u, n)
                if any(
                    c["kind"] in ("ConstructorAttr", "DestructorAttr", "NakedAttr", "AliasAttr")
                    for c in children(n)
                ):
                    fail(n, "special function linkage or calling convention")
                for item in walk(n):
                    if item.get("kind") == "VarDecl" and item.get("storageClass") == "static":
                        local_key = f"c_static{len(self.globals)}_{ident(item['name'])}"
                        u.globals[item["id"]] = local_key
                        self.globals[local_key] = (u, item)
                        self.stateful.add(key)
            elif n["kind"] == "VarDecl":
                key = u.symbol(n["name"])
                u.globals[n["id"]] = key
                if n.get("storageClass") == "extern" and not n.get("init"):
                    continue
                if key in self.globals:
                    prev_unit, prev = self.globals[key]
                    if prev_unit is not u or prev.get("init") and n.get("init"):
                        fail(n, f"duplicate global {key}")
                    if not n.get("init"):
                        continue
                self.globals[key] = (u, n)
            elif n["kind"] not in {
                "FunctionDecl",
                "TypedefDecl",
                "RecordDecl",
                "EnumDecl",
                "StaticAssertDecl",
                "EmptyDecl",
            }:
                fail(n, "unsupported top-level " + n["kind"])

    def require(self, key, shared=()):
        """Queue a concrete calling convention once, even for recursion."""
        self.required[key, shared] = None
        if not shared:
            return key
        return self.shared_calls.setdefault(
            (key, shared), f"c_shared_{len(self.shared_calls)}_{key}"
        )

    def select(self):
        """Retain explicitly requested entry points and their direct dependencies."""
        selected = set()
        needed_globals = set()
        pending = []
        for name in self.options.functions:
            matches = [k for k, (_, n) in self.functions.items() if n["name"] == name]
            if len(matches) != 1:
                raise Rejected(f"expected one definition of {name}, found {len(matches)}")
            self.require(matches[0])
            pending.extend(matches)
        while pending:
            key = pending.pop()
            if key in selected:
                continue
            selected.add(key)
            unit, fn = self.functions[key]
            for n in walk(fn):
                obj = n.get("referencedDecl", {})
                if obj.get("kind") == "FunctionDecl":
                    dependency = unit.symbol(obj["name"])
                    if dependency in self.functions:
                        pending.append(dependency)
                for id_ in (n.get("id"), obj.get("id")):
                    if id_ in unit.globals:
                        needed_globals.add(unit.globals[id_])
        self.functions = {key: v for key, v in self.functions.items() if key in selected}
        self.globals = {key: v for key, v in self.globals.items() if key in needed_globals}
        self.stateful.intersection_update(selected)

    def resolve(self):
        self.signatures = {
            k: signature(u.types, n, u.globals, system_free=u.symbol("free") not in self.functions)
            for k, (u, n) in self.functions.items()
        }
        calls = {}
        forwarded = []
        for key, (u, fn) in self.functions.items():
            calls[key] = set()
            args_by_id = {a["id"]: i for i, a in enumerate(children(fn, "ParmVarDecl"))}
            literals = {
                x["id"]
                for x in walk(fn)
                if x.get("kind") == "VarDecl"
                and x.get("init")
                and "*" in x["type"]["qualType"]
                and strip(children(x)[0]).get("kind") == "StringLiteral"
            }
            used = nodes.used_by(u.types, fn, self.signatures[key])
            if used:
                self.pools.update(used)
                self.stateful.add(key)
            for n in walk(fn):
                if n.get("kind") == "CallExpr":
                    callee, *args = children(n)
                    target = ref(callee)
                    if target.get("kind") == "FunctionDecl":
                        called = u.symbol(target["name"])
                        sig = self.signatures.get(called)
                        if sig:
                            for index, arg in enumerate(args):
                                slot = args_by_id.get(ref(arg).get("id"))
                                if (
                                    slot is not None
                                    and self.signatures[key].params[slot].tag == "ptr"
                                ):
                                    forwarded.append((key, slot, called, index))
                            nulls = frozenset(i for i, x in enumerate(args) if is_null(x))
                            frozen = read_only_arguments(args, sig, literals)
                            if frozen:
                                self.warn(
                                    f"{called} borrows literals or shared rows as read-only slices."
                                )
                            self.signatures[called] = replace(
                                sig, nullable=sig.nullable | nulls, readonly=sig.readonly | frozen
                            )
                obj = n.get("referencedDecl", {})
                if obj.get("kind") == "FunctionDecl":
                    calls[key].add(u.symbol(obj["name"]))
                    if (
                        obj["name"] in ("rand", "srand")
                        and u.symbol(obj["name"]) not in self.functions
                    ):
                        self.random = True
                        self.stateful.add(key)
                if obj.get("id") in u.globals:
                    field = u.globals[obj["id"]]
                    if field not in self.globals:
                        fail(n, f"unresolved global {field}; use --project with its definition")
                    other, decl = self.globals[field]
                    if u.types.of(obj) != other.types.of(decl):
                        fail(n, f"conflicting declarations for {field}")
                    self.stateful.add(key)
        # If a wrapper passes an argument straight through to a nullable
        # parameter, its exported interface must also accept None. Iterate
        # through chains of wrappers, including mutually recursive ones.
        changed = True
        while changed:
            changed = False
            for caller, slot, callee, index in forwarded:
                sig = self.signatures[caller]
                if index in self.signatures[callee].nullable and slot not in sig.nullable:
                    self.signatures[caller] = replace(sig, nullable=sig.nullable | {slot})
                    changed = True
                dest = self.signatures[callee]
                if slot in sig.readonly and index not in dest.readonly:
                    self.signatures[callee] = replace(dest, readonly=dest.readonly | {index})
                    changed = True
        while True:
            more = {k for k, v in calls.items() if v & self.stateful} - self.stateful
            if not more:
                break
            self.stateful.update(more)

    def record_definitions(self):
        # Field lookup can discover further nested records. Visit only the
        # reachable type graph for bounded --function migrations.
        for unit in self.units:
            types = unit.types
            needed = (
                types.used_records
                if self.options.functions or self.options.headers
                else types.records.keys()
            )
            seen = set()
            while needed - seen:
                for key in sorted(needed - seen):
                    fields = types.fields(Type(key))
                    if key in self.records and fields != self.records[key]:
                        fail(types.records[key], f"incompatible record definitions for {key}")
                    self.records[key] = fields
                    seen.add(key)
        for key, fields in self.records.items():
            contents = "\n".join(f"pub {k}: {t.rust}," for k, t in fields)
            yield f"#[repr(C)]\n#[derive(Clone, Copy)]\npub struct {key} {{\n{contents}\n}}"

    def state(self):
        from .lower import Lower

        fields, init = [], []
        if self.pools:
            self.helper("nodes")
            self.warn(
                "Heap nodes use per-instance storage and checked IDs. Keep each ID with its originating CState."
            )
            for tag in sorted(self.pools):
                fields.append(f"pub c_nodes_{tag}: CNodes<{tag}>,")
                init.append(f"c_nodes_{tag}: CNodes::new(),")
        if self.random:
            self.helper("random")
            self.warn("rand and srand use a per-instance glibc-compatible sequence.")
            fields.append("c_rng: CSequence,")
            init.append("c_rng: CSequence::seeded(1),")
        for k, (u, n) in self.globals.items():
            if n.get("tls") or n.get("tlsKind"):
                fail(n, "thread-local state requires an explicit concurrency model")
            t = u.types.of(n)
            if t.tag == "ptr":
                value = strip(n["inner"][0]) if n.get("init") else {}
                if t.item.const and t.item.tag == "i8" and value.get("kind") == "StringLiteral":
                    fields.append(f"pub {k}: &'static [i8],")
                    init.append(f"{k}: &{Lower(self, u).val(value)},")
                    continue
                fail(n, "persistent pointer needs an ownership model")
            value = Lower(self, u).initializer(n, t)
            fields.append(f"pub {k}: {t.rust},")
            init.append(f"{k}: {value},")
        self.warn(
            "Persistent C variables are fields of CState. Pass one mutable state per program instance."
        )
        return (
            "pub struct CState {\n" + "\n".join(fields) + "\n}\n\n"
            "impl CState { pub fn new() -> Self { Self {\n" + "\n".join(init) + "\n} } }"
        )

    def emit(self):
        from .lower import Lower

        if self.options.functions:
            self.select()
        if not self.functions and not self.globals:
            return ""
        self.resolve()
        self.context_types = callbacks.context_types(self)
        self.comparisons = callbacks.sort_types(self)
        for key, element in self.comparisons.items():
            for index in (0, 1):
                self.context_types[key, index, -1] = element
        body = []
        if self.globals or self.random or self.pools:
            body.append(self.state())
        if not self.options.functions:
            for key, (_, node) in self.functions.items():
                if node.get("storageClass") != "static":
                    self.require(key)
        # Selected helpers are generated with exactly the calling conventions
        # their callers need. This includes multiple cursors into one buffer.
        emitted = set()
        while True:
            if not self.required.keys() - emitted:
                if self.options.functions:
                    break
                called = {key for key, _ in emitted}
                pending = next((key for key in self.functions if key not in called), None)
                if pending is None:
                    break
                self.require(pending)
            for spec in list(self.required):
                if spec in emitted:
                    continue
                key, indices = spec
                u, n = self.functions[key]
                try:
                    body.append(Lower(self, u).function(key, n, indices))
                except Rejected as e:
                    raise Rejected(f"{n.get('source', u.path)}: {n['name']}: {e}") from e
                emitted.add(spec)
        if "c_entry" in self.functions:
            sig = self.signatures["c_entry"]
            if sig.result != INT:
                raise Rejected("entry point must return int")
            args = []
            setup = ""
            if sig.params:
                self.helper("args")
                setup = "let mut c_args = c_arguments();"
                args.extend(["(c_args.len()-1) as i32", "&mut c_args"])
            if "c_entry" in self.stateful:
                args.append("&mut CState::new()")
            body.append(f"fn main() {{ {setup} std::process::exit(c_entry({', '.join(args)})); }}")
        records = list(self.record_definitions())
        if any(t.tag == "CNodeId" for fields in self.records.values() for _, t in fields):
            self.helper("nodes")
        return "\n\n".join([*self.helpers.values(), *records, *body])
