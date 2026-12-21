"""Function pointers that can be expressed as safe, typed Rust function values."""

from dataclasses import replace

from .c import Rejected
from .model import children, fail, is_null, ref, strip


def origin(callback):
    result = callback.item
    candidates = [
        i
        for i, p in enumerate(callback.parameters)
        if p.tag == "ptr" and p.item.plain() == result.item.plain()
    ]
    if len(candidates) != 1:
        raise Rejected("callback pointer result needs exactly one matching input buffer")
    return candidates[0]


def rust_type(callback):
    result = callback.item
    if result.tag == "ptr":
        origin(callback)
        ret = "Option<usize>"
    else:
        ret = result.rust
    params = ", ".join(t.rust for t in callback.parameters)
    return f"Option<fn({params}) -> {ret}>"


def reference(ctx, node):
    obj = ref(node)
    if obj.get("kind") != "FunctionDecl":
        fail(node, "function reference needs a known local definition")
    key = ctx.unit.symbol(obj["name"])
    if key not in ctx.program.functions or key in ctx.program.stateful:
        fail(node, "callback needs a definition without implicit persistent state")
    ctx.program.require(key)
    return f"Some({key})"


def call(ctx, node):
    callee, *args = children(node)
    signature = ctx.types.of(callee)
    if signature.tag != "callback" or len(signature.parameters) != len(args):
        fail(node, "indirect call requires a fixed callback signature")
    function = ctx.val(callee)
    params = []
    pointers = {}
    for i, (t, arg) in enumerate(zip(signature.parameters, args)):
        if t.tag == "ptr":
            p = ctx.ptr(arg)
            pointers[i] = p
            params.append(p.borrow(not t.item.const))
        else:
            params.append(ctx.val(arg))
    code = f'({function}).expect("null C callback")({", ".join(params)})'
    if signature.item.tag != "ptr":
        return code
    p = pointers[origin(signature)]
    if p.position:
        fail(node, "a callback returning an offset requires a full input buffer")
    ctx.program.warn("Callback pointer results are optional offsets into their matching buffer.")
    return replace(p, position=code)


def context_types(program):
    """Infer a concrete record only along observed callback/context connections.

    Slots are (function, argument, callback argument), with -1 for plain
    arguments. Different callbacks may transport different records. A cast in
    an unrelated function never changes the type of an opaque parameter.
    """
    slots = {}
    direct = {}
    for key, sig in program.signatures.items():
        for i, t in enumerate(sig.params):
            items = enumerate(t.parameters) if t.tag == "callback" else [(-1, t)]
            for j, part in items:
                if part.tag == "ptr" and part.item.tag == "()":
                    slots[key, i, j] = set()
    if not any(j >= 0 for _, _, j in slots):
        return {}

    def connect(a, b):
        if a in slots and b in slots:
            slots[a].add(b)
            slots[b].add(a)

    from .model import walk

    for key, (unit, fn) in program.functions.items():
        args = {n["id"]: i for i, n in enumerate(children(fn, "ParmVarDecl"))}
        for n in walk(fn):
            if n.get("kind") != "CallExpr":
                continue
            callee, *values = children(n)
            obj = ref(callee)
            target = unit.symbol(obj["name"]) if obj.get("kind") == "FunctionDecl" else None
            for index, value in enumerate(values):
                decl = ref(value)
                here = (key, args.get(decl.get("id")), -1)
                if target:
                    slot = (target, index, -1)
                    if decl.get("kind") == "FunctionDecl":
                        implementation = unit.symbol(decl["name"])
                        if implementation in program.signatures:
                            for j in range(len(program.signatures[implementation].params)):
                                connect((target, index, j), (implementation, j, -1))
                    if slot in slots and here not in slots:
                        original = strip(value)
                        if not is_null(value) and original.get("type"):
                            ty = unit.types.of(original)
                            if ty.tag == "ptr" and ty.item.tag in unit.types.records:
                                direct.setdefault(slot, set()).add(ty.item.plain())
                else:
                    slot = (key, args.get(obj.get("id")), index)
                connect(slot, here)
    resolved = {}
    pending = set(slots)
    while pending:
        todo = [min(pending)]
        group = set()
        while todo:
            slot = todo.pop()
            if slot not in group:
                group.add(slot)
                todo.extend(slots[slot] - group)
        pending -= group
        if not any(j >= 0 for _, _, j in group):
            continue
        candidates = {t for slot in group for t in direct.get(slot, ())}
        if len(candidates) > 1:
            raise Rejected("callback context used with incompatible record types")
        if candidates:
            record = candidates.pop()
            program.warn(f"Bound an opaque callback context to a checked {record.tag} slice.")
            for slot in group:
                resolved[slot] = record
    return resolved


def parameter(program, key, index, t):
    def concrete(j, p):
        record = program.context_types.get((key, index, j))
        if record:
            return replace(p, item=replace(record, const=p.item.const))
        return p

    if t.tag == "callback":
        return replace(t, parameters=tuple(concrete(j, p) for j, p in enumerate(t.parameters)))
    return concrete(-1, t)


def comparator(unit, arg):
    value = strip(arg)
    if value.get("kind") == "CStyleCastExpr" and value.get("castKind") in ("BitCast", "NoOp"):
        value = strip(children(value)[0])
    target = ref(value)
    if target.get("kind") != "FunctionDecl":
        fail(arg, "qsort requires a named comparison function")
    return unit.symbol(target["name"])


def sort_types(program):
    """Specialize a direct qsort comparator to its one proven element type."""
    from .model import INT, walk

    result = {}
    for unit, fn in program.functions.values():
        for n in walk(fn):
            if n.get("kind") != "CallExpr":
                continue
            callee, *args = children(n)
            if (
                ref(callee).get("name") != "qsort"
                or unit.symbol("qsort") in program.functions
                or len(args) != 4
            ):
                continue
            key = comparator(unit, args[3])
            sig = program.signatures.get(key)
            if (
                not sig
                or key in program.stateful
                or sig.result != INT
                or len(sig.params) != 2
                or sig.nullable
                or any(p.tag != "ptr" or not p.item.const for p in sig.params)
            ):
                fail(
                    n,
                    "qsort needs a local comparator of two const pointers without persistent state",
                )
            source = unit.types.of(strip(args[0]))
            if (
                source.tag not in ("ptr", "array", "vla")
                or source.item.const
                or source.item.contains_pointer
                or source.item.tag == "()"
            ):
                fail(n, "qsort requires a mutable array of typed values")
            if key in result and source.item != result[key]:
                fail(n, "qsort comparator used with incompatible element types")
            if any(p.item.tag != "()" for p in sig.params):
                if any(p.item.plain() != source.item for p in sig.params):
                    fail(n, "qsort comparator and array element types differ")
                program.warn(
                    f"qsort calls {key} directly with typed elements instead of an incompatible "
                    "C function pointer cast",
                    repair=True,
                )
            result[key] = source.item
    return result


def sort(ctx, n, args):
    key = comparator(ctx.unit, args[3])
    item = ctx.program.comparisons.get(key)
    data = ctx.ptr(args[0])
    if not item or item != data.item or data.node:
        fail(n, "qsort comparator cannot borrow the requested storage")
    ctx.program.require(key)
    ctx.warn(f"qsort uses {key} on two read-only elements. Equal elements can change order.")
    return (
        f"{{ let c_count = ({ctx.val(args[1])}) as usize; let c_width = ({ctx.val(args[2])}) as usize; "
        f'assert!(c_width == std::mem::size_of::<{item.rust}>(), "qsort element size mismatch"); '
        f"let c_data = {data.borrow(True)}; c_data[..c_count].sort_unstable_by(|c_a,c_b| "
        f"{key}(std::slice::from_ref(c_a), std::slice::from_ref(c_b)).cmp(&0)); }}"
    )
