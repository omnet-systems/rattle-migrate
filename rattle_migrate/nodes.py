"""Heap-backed, self-referential C records use indexed storage with generations."""

from . import storage
from .c import Rejected
from .model import children, fail, is_null, ref, strip, walk
from .values import Pointer, receiver


def used_by(types, function, signature):
    if not types.linked:
        return set()
    used = set()

    def consider(t):
        while t.tag in ("ptr", "array", "vla"):
            t = t.item
        if t.tag in types.linked:
            used.add(t.tag)

    for t in (*signature.params, signature.result):
        consider(t)
    for x in walk(function):
        # A wrapper record can carry links to a different pool. A function
        # reaching it through a field also needs access to that pool.
        if x.get("kind") in ("VarDecl", "MemberExpr"):
            consider(types.of(x))
    return used


def pointer(item, position):
    return Pointer("c_state.c_nodes_" + item.tag, item, position, node=True)


def value(p, item):
    if not p.base:
        return f"{{ let _ = {p.option}; None::<CNodeId> }}"
    if not p.node or p.item.tag != item.tag:
        raise Rejected("node links require a heap node of the same type")
    return p.option


def new(ctx, expr, item):
    if expr is None or is_null(expr):
        return "None::<CNodeId>"
    info = storage.allocation(ctx, expr)
    if info is None:
        return value(ctx.ptr(expr), item)
    key, args = info
    if key not in ("malloc", "calloc") or ctx.unit.symbol(key) in ctx.program.functions:
        fail(expr, "unsupported node allocator")
    sizes = [strip(x) for x in args]
    if key == "calloc":
        sizes = [x for x in sizes if not (x.get("kind") == "IntegerLiteral" and x["value"] == "1")]
    if len(sizes) != 1 or sizes[0].get("name") != "sizeof":
        fail(expr, "each node allocation must be exactly sizeof the record")
    query = sizes[0]
    allocated = (
        ctx.types.parse(query["argType"]["qualType"])
        if "argType" in query
        else ctx.types.of(query["inner"][0])
    )
    if allocated.plain() != item.plain():
        fail(expr, "node allocation has the wrong element size")
    if key == "malloc":
        ctx.warn(f"zero-initialized allocated {item.tag} node", repair=True)
    return f"c_state.c_nodes_{item.tag}.insert({ctx.types.zero(item)})"


def subscript(ctx, n):
    base, idx = children(n)
    table = ctx.ptr(base)
    if table.item.tag != "ptr" or table.item.item.tag not in ctx.types.linked:
        fail(n, "only tables of node links have addressable entries")
    return table.element(ctx.val(idx))


def member(ctx, n):
    base = n["inner"][0]
    root = ctx.ptr(base).element() if n.get("isArrow") else ctx.val(base)
    from .model import ident

    return f"{receiver(root)}.{ident(n['name'])}"


def assign(ctx, lhs, rhs):
    target = strip(lhs)
    item = ctx.types.of(target).item
    val = new(ctx, rhs, item)
    key = ref(lhs).get("id")
    if key in ctx.pointers and ctx.pointers[key].node:
        place = ctx.pointers[key].position
        stored = "c_link"
    elif target["kind"] in ("MemberExpr", "ArraySubscriptExpr"):
        place = member(ctx, target) if target["kind"] == "MemberExpr" else subscript(ctx, target)
        stored = "c_link.unwrap_or(CNodeId(0))"
    else:
        fail(lhs, "node destination must be a local, a field or a table element")
    return pointer(item, f"{{ let c_link = {val}; {place} = {stored}; c_link }}")
