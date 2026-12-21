"""Recognize local typed allocations and keep their ownership in safe Vecs."""

from dataclasses import replace

from .model import children, fail, ref, strip
from .values import Pointer

ALLOCATE = """fn c_allocate<T: Copy>(data: &mut Vec<T>, count: u64, width: u64, zero: T) -> Option<usize> {
    let size = std::mem::size_of::<T>() as u64;
    let bytes = count.checked_mul(width)?;
    assert!(size != 0 && bytes % size == 0, "allocation holds a partial element");
    let len = (bytes / size) as usize;
    let mut fresh = Vec::new();
    if fresh.try_reserve_exact(len).is_err() { return None; }
    fresh.resize(len, zero);
    *data = fresh;
    Some(0usize)
}"""


def allocation(ctx, node):
    node = strip(node, ("CStyleCastExpr", "ImplicitCastExpr", "ParenExpr"))
    if node.get("kind") == "CallExpr":
        callee, *args = children(node)
        key = ref(callee).get("name")
        if key:
            sig = ctx.program.signatures.get(ctx.unit.symbol(key))
            if sig and sig.storage == "owned":
                return "owned", node
        if key in ("malloc", "calloc", "realloc"):
            return key, args
    return None


def allocate(ctx, node, info):
    key, args = info
    t = ctx.types.of(node)
    storage = ctx.owners[node["id"]]
    if key == "owned":
        expr = ctx.call(args, transfer=True)
        return Pointer(
            storage,
            t.item,
            f"match {expr} {{ Some(c_data) => {{ {storage} = c_data; Some(0usize) }}, None => None }}",
        )
    if ctx.unit.symbol(key) in ctx.program.functions:
        fail(node, "project-specific allocator requires an ownership model")
    if key == "realloc" and len(args) == 2:
        previous = ctx.ptr(args[0])
        if not previous.base:
            allocated = allocate(ctx, node, ("malloc", args[1:]))
            return replace(
                allocated, position=f"{{ let _ = {previous.option}; {allocated.option} }}"
            )
        if (
            previous.base not in ctx.owned_buffers
            or previous.base == storage
            or previous.item.plain() != t.item.plain()
            or t.item.tag == "ptr"
        ):
            fail(node, "realloc needs distinct local owners of the same element type")
        ctx.warn(
            "realloc zero-fills growth, invalidates old cursors on success and releases zero-size requests",
            repair=True,
        )
        ctx.program.helper("resize")
        ctx.program.helpers["allocate"] = ALLOCATE
        zero = ctx.types.zero(t.item)
        pos = (
            f"{{ let c_size = {ctx.val(args[1])}; match {previous.option} {{ "
            f"None => c_allocate(&mut {storage}, c_size, 1u64, {zero}), "
            f"Some(0) => c_resize(&mut {previous.base}, &mut {storage}, c_size, {zero}), "
            'Some(_) => panic!("realloc of interior pointer"), } }'
        )
        return Pointer(storage, t.item, pos)
    if len(args) != (2 if key == "calloc" else 1):
        fail(node, "invalid allocation argument count")
    if t.tag != "ptr" or t.item.tag == "()":
        fail(node, "allocation must have a concrete non-pointer element type")
    if key == "malloc":
        ctx.warn(f"zero-initialized malloc storage for {node['name']}", repair=True)
    count = ctx.val(args[0])
    width = ctx.val(args[1]) if key == "calloc" else "1u64"
    if ctx.types.is_node(t.item):
        ctx.program.helpers["allocate"] = ALLOCATE
        return Pointer(storage, t.item, f"c_allocate(&mut {storage}, {count}, {width}, CNodeId(0))")
    if t.item.tag == "ptr":
        if not t.item.item.numeric:
            fail(node, "row allocation requires numeric elements")
        ctx.program.helper("rows")
        ctx.program.warn("Allocated pointer tables use owned optional rows.")
        return Pointer(storage, t.item, f"c_rows(&mut {storage}, {count}, {width})")
    ctx.program.helpers["allocate"] = ALLOCATE
    ctx.program.warn("Heap storage uses owned Vecs. Allocation failure maps to a null cursor.")
    return Pointer(
        storage, t.item, f"c_allocate(&mut {storage}, {count}, {width}, {ctx.types.zero(t.item)})"
    )


def row_place(ctx, node):
    node = strip(node, ("ImplicitCastExpr", "CStyleCastExpr", "ParenExpr"))
    if (
        node.get("kind") != "ArraySubscriptExpr"
        or ctx.types.of(node).tag != "ptr"
        or ctx.types.is_node(ctx.types.of(node))
    ):
        return None
    table, subscript = children(node)
    if ctx.argv and ref(table).get("id") == ctx.argv:
        return None
    table = ctx.ptr(table)
    if table.item.tag != "ptr" or not table.item.item.numeric:
        fail(node, "unsupported row element")
    return table.element(ctx.val(subscript))


def set_row(ctx, lhs, rhs):
    dest = row_place(ctx, lhs)
    if not dest:
        return None
    info = allocation(ctx, rhs)
    if not info or info[0] == "owned":
        fail(lhs, "only direct, uniquely owned row allocations are supported")
    temp = ctx.fresh("row_data")
    ctx.owners[lhs["id"]] = temp
    p = allocate(ctx, {**lhs, "name": "array row"}, info)
    return (
        f"{{ let mut {temp} = Vec::new(); let c_success = {p.option}; "
        f"{dest} = c_success.map(|_| {temp}); }}"
    )


def release(ctx, node):
    row = row_place(ctx, node)
    if row:
        return f"{{ drop(({row}).take()); }}"
    target = ref(node)
    key = target.get("id")
    p = ctx.ptr(node)
    if p.node and p.base:
        return f"{{ let c_id = {p.option}; {p.base}.remove(c_id); }}"
    if not p.base and p.position == "None":
        return "()"
    if key not in ctx.pointers or p.base not in ctx.owned_buffers:
        fail(node, "free requires an identifiable local allocation")
    var = ctx.pointers[key].position
    if not var or p.position != var:
        fail(node, "free needs a named local pointer")
    # Moving the allocation means all following uses of the old storage
    # are rejected by the mandatory borrow check, even through aliases.
    return (
        f'{{ if let Some(c_pos) = {var} {{ assert!(c_pos == 0, "free of interior pointer"); '
        f"drop({p.base}); {var} = None; }} }}"
    )


def memory(ctx, n, key, args):
    dest = ctx.ptr(args[0])
    count = ctx.val(args[2])
    t = dest.item.plain()
    if not t.numeric or t.tag == "bool":
        fail(n, "byte operation on non-numeric storage")
    size = int(t.tag[1:]) // 8
    setup = (
        f"let c_bytes = ({count}) as usize; "
        f'assert!(c_bytes % {size} == 0, "partial element in byte operation"); '
        f"let c_len = c_bytes / {size}; "
    )
    if key == "memset":
        value = f"{t.tag}::from_ne_bytes([({ctx.val(args[1])}) as u8; {size}])"
        return f"{{ {setup} let c_byte = {value}; ({dest.borrow(True)})[..c_len].fill(c_byte); }}"
    source = ctx.ptr(args[1])
    if t != source.item.plain():
        fail(n, "byte copy requires matching element representations")
    if dest.base == source.base:
        if dest.scalar or source.scalar or dest.item.const:
            fail(n, "ambiguous or immutable copy destination")
        if key == "memcpy":
            ctx.warn("used overlap-safe copying for memcpy within one buffer", repair=True)
        return (
            f"{{ {setup} let c_from: usize = {source.index}; let c_to: usize = {dest.index}; "
            'let c_end = c_from.checked_add(c_len).expect("copy length overflow"); '
            f"({dest.base}).copy_within(c_from..c_end,c_to); }}"
        )
    return (
        f"{{ {setup} let c_source = {source.borrow()}; "
        f"({dest.borrow(True)})[..c_len].copy_from_slice(&c_source[..c_len]); }}"
    )


def literal_binding(ctx, node, expression, *, initialize):
    """Materialize each static string result once, even when a cursor is rebound."""
    original = strip(expression)
    if original.get("kind") == "CallExpr":
        name = ref(original["inner"][0]).get("name")
        signature = ctx.program.signatures.get(ctx.unit.symbol(name)) if name else None
        if not signature or signature.storage != "literal":
            return None
        value = ctx.call(original, transfer=True)
    elif original.get("kind") == "StringLiteral":
        value = None
    else:
        return None
    t = ctx.types.of(node)
    if t.tag != "ptr" or t.item.tag != "i8":
        fail(node, "string result needs a character cursor")
    var = ctx.names[node["id"]]
    backing = ctx.fresh("text")
    ctx.pointers[node["id"]] = Pointer(backing, replace(t.item, const=True), var)
    lhs = f"let mut {var}: Option<usize>" if initialize else var
    if value is None:
        return f"let {backing}: &[i8] = &{ctx.val(original)}; {lhs} = Some(0usize);"
    selected = ctx.fresh("result")
    return (
        f"let {selected} = {value}; let {backing} = {selected}.unwrap_or(&[]); "
        f"{lhs} = {selected}.map(|_| 0usize);"
    )


def literal_return(ctx, node):
    from .model import is_null

    if is_null(node):
        return "None"
    node = strip(node)
    if node.get("kind") == "ConditionalOperator":
        test, a, b = children(node)
        return f"if {ctx.condition(test)} {{ {literal_return(ctx, a)} }} else {{ {literal_return(ctx, b)} }}"
    if node.get("kind") != "StringLiteral":
        fail(node, "string result needs a literal")
    return f"Some(&{ctx.val(node)})"


def allocation_diagnostic(ctx, test, body):
    """Recognize a literal perror at the start of an allocator failure arm."""
    from .model import is_null

    test = strip(test)
    if test.get("opcode") == "!":
        operand = strip(test["inner"][0])
    elif test.get("opcode") == "==" and any(is_null(x) for x in children(test)):
        a, b = children(test)
        operand = strip(a if is_null(b) else b)
    else:
        return None
    if operand.get("kind") == "ArraySubscriptExpr":
        operand = strip(operand["inner"][0])
    if ref(operand).get("id") not in ctx.owners:
        return None
    items = children(body) if body["kind"] == "CompoundStmt" else [body]
    if (
        items
        and items[0].get("kind") == "CallExpr"
        and ref(items[0]["inner"][0]).get("name") == "perror"
    ):
        return items[0]["id"]
    return None
