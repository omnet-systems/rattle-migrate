"""Recognize local typed allocations and keep their ownership in safe Vecs."""

from dataclasses import replace

from .c import Rejected
from .model import children, fail, has_side_effects, is_null, ref, strip, walk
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


def loop_root(ctx, source):
    """Find an already-live root without evaluating any offsets or calls."""
    source = strip(source)
    if source.get("opcode") == "&":
        target = strip(children(source)[0])
        if target.get("kind") == "ArraySubscriptExpr":
            source = children(target)[0]
        else:
            key = ref(target).get("id")
            if key in ctx.names and ctx.types.of(target).numeric:
                return Pointer(ctx.names[key], ctx.types.of(target), scalar=True)
            return None
    elif source.get("opcode") in ("+", "-") and source.get("kind") == "BinaryOperator":
        left, right = children(source)
        source = left if ctx.types.of(left).tag == "ptr" else right
    obj = ref(source)
    key = obj.get("id")
    if key in ctx.pointers:
        p = ctx.pointers[key]
        return p if p.base and not p.row and not p.node else None
    if key in ctx.names:
        t = ctx.types.of(obj)
        if t.tag in ("array", "vla"):
            return Pointer(ctx.names[key], t.item)
    return None


def seed_loop_cursors(ctx, parts):
    """A null cursor on entry may be non-null on later trips round the loop."""
    empty = {key for key, p in ctx.pointers.items() if not p.base}
    if not empty:
        return
    roots = {}
    for part in parts:
        for node in walk(part):
            if node.get("opcode") != "=":
                continue
            lhs, rhs = children(node)
            key = ref(lhs).get("id")
            if key in empty and not is_null(rhs):
                roots.setdefault(key, set()).add(loop_root(ctx, rhs))
    for key, candidates in roots.items():
        p = ctx.pointers[key]
        root = next(iter(candidates)) if len(candidates) == 1 else None
        if root and root.item.plain() == p.item.plain() and (not root.item.const or p.item.const):
            ctx.pointers[key] = replace(p, base=root.base, scalar=root.scalar)
        else:
            ctx.pointers[key] = replace(p, carried=True)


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
            if previous.carried:
                fail(node, "realloc of a loop-carried cursor needs a known allocation")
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


def owned_element(types, item):
    if types.is_node(item):
        return "CNodeId"
    if item.tag == "ptr":
        if not item.item.numeric:
            raise Rejected("owned rows need numeric elements")
        return f"Option<Vec<{item.item.rust}>>"
    return item.rust


def row_place(ctx, node, *, readonly=False):
    node = strip(node, ("ImplicitCastExpr", "CStyleCastExpr", "ParenExpr"))
    if (
        not (
            node.get("kind") == "ArraySubscriptExpr"
            or node.get("opcode") == "*"
            and node.get("kind") == "UnaryOperator"
        )
        or ctx.types.of(node).tag != "ptr"
        or ctx.types.is_node(ctx.types.of(node))
    ):
        return None
    table, *subscript = children(node)
    if ctx.argv and ref(table).get("id") == ctx.argv:
        return None
    table = ctx.ptr(table)
    if table.item.tag != "ptr" or not table.item.item.numeric:
        fail(node, "unsupported row element")
    if readonly:
        table = replace(table, item=replace(table.item, const=True))
    return table.element(ctx.val(subscript[0]) if subscript else None)


def row_pointer(ctx, n, row):
    if has_side_effects(n):
        fail(n, "row selection with side effects needs a named index")
    return Pointer(
        f'({row}).as_mut().expect("missing C row")',
        ctx.types.of(n).item,
        f"({row}).as_ref().map(|_| 0usize)",
        row=True,
    )


def stable_row_parameters(fn, signature):
    """Prove that a table can only be indexed or forwarded to itself.

    A live borrow of a row across a recursive call would exclude access to
    the rest of the table. Retain its index instead, but only if the row
    slots cannot be reassigned, freed or passed to another function.
    """
    tables = {
        arg["id"]: i
        for i, arg in enumerate(children(fn, "ParmVarDecl"))
        if signature.params[i].tag == "ptr" and signature.params[i].item.tag == "ptr"
    }
    if not tables:
        return set()
    seen = {key: set() for key in tables}
    safe, recursive = set(), set()
    for part in walk(fn):
        kind = part.get("kind")
        if kind == "DeclRefExpr":
            key = ref(part).get("id")
            if key in tables:
                seen[key].add(part["id"])
        elif kind == "CallExpr":
            target, *args = children(part)
            if ref(target).get("id") == fn["id"]:
                for i, arg in enumerate(args):
                    key = ref(arg).get("id")
                    if tables.get(key) == i:
                        safe.add(strip(arg)["id"])
                        recursive.add(key)
        elif kind == "ArraySubscriptExpr" or (kind == "VarDecl" and part.get("init")):
            row = strip(children(part)[0])
            if row.get("kind") == "ArraySubscriptExpr":
                source = strip(children(row)[0])
                if ref(source).get("id") in tables:
                    safe.add(source["id"])
    return {key for key in recursive if seen[key].issubset(safe)}


def captured_row(ctx, source, var, item):
    table, index = children(source)
    key = ref(table).get("id")
    if key not in ctx.stable_rows:
        return None
    row = ctx.fresh("row")
    cursor = ctx.pointers[key]
    offset = ctx.val(index)
    actual = cursor.shifted(offset).index if cursor.position else f"({offset}) as usize"
    slot = f"{cursor.base}[{row}]"
    method = "as_ref" if item.const else "as_mut"
    pointer = Pointer(f'{slot}.{method}().expect("missing C row")', item, var)
    return pointer, (f"let {row} = {actual}; let mut {var} = {slot}.as_ref().map(|_| 0usize);")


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


def move_after_free(ctx, previous, assignment):
    """Recognize free(a); a=b; when both names uniquely own a vector.

    In a loop this changes the allocation at run time. Changing the cursor's
    origin during translation would leave the next iteration reading a.
    """
    if (
        not previous
        or previous.get("kind") != "CallExpr"
        or assignment.get("opcode") != "="
        or ctx.unit.symbol("free") in ctx.program.functions
    ):
        return None
    callee, *args = children(previous)
    if ref(callee).get("name") != "free" or len(args) != 1:
        return None
    lhs, rhs = children(assignment)
    dest, source = ref(lhs).get("id"), ref(rhs).get("id")
    if dest != ref(args[0]).get("id") or source == dest:
        return None
    a, b = ctx.pointers.get(dest), ctx.pointers.get(source)
    if (
        not a
        or not b
        or a.item != b.item
        or a.node
        or b.node
        or a.base != ctx.owners.get(dest)
        or b.base != ctx.owners.get(source)
        or any(
            p.base in (a.base, b.base) for k, p in ctx.pointers.items() if k not in (dest, source)
        )
    ):
        return None
    ctx.warn("Moved a uniquely owned allocation after freeing its predecessor.")
    return f"{a.base} = {b.base}; {a.position} = {b.position};"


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
