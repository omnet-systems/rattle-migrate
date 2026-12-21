"""Recognize complete, ordered writes to fresh numeric allocations."""

from .model import children, ref, strip, walk
from .storage import allocation


def bound(node, *, fixed=False):
    node = strip(node)
    allowed = ("int", "unsigned int") if fixed else ("int",)
    if node.get("type", {}).get("qualType") not in allowed:
        return None
    if node.get("kind") == "IntegerLiteral":
        return ("number", node["value"])
    if node.get("kind") == "DeclRefExpr" and ref(node).get("kind") in ("ParmVarDecl", "VarDecl"):
        return ("variable", ref(node)["id"])
    return None


def loop_index(loop, limit, *, fixed=False):
    init, _, test, step, _ = children(loop)
    if test.get("opcode") != "<" or step.get("opcode") != "++":
        return None
    index, stop = children(test)
    if bound(stop, fixed=fixed) != limit or not bound(index, fixed=fixed):
        return None
    key = ref(index).get("id")
    if not key or ref(children(step)[0]).get("id") != key:
        return None
    if init.get("kind") == "DeclStmt" and len(children(init)) == 1:
        var = children(init)[0]
        if var.get("id") != key or not var.get("init"):
            return None
        start = children(var)[0]
    elif init.get("opcode") == "=" and ref(children(init)[0]).get("id") == key:
        start = children(init)[1]
    else:
        return None
    return key if bound(start, fixed=fixed) == ("number", "0") else None


def writes_to(node, keys):
    return (
        node.get("opcode") in ("=", "++", "--") or node.get("kind") == "CompoundAssignOperator"
    ) and ref(children(node)[0]).get("id") in keys


def first_store(loop, index, owner):
    body = children(loop)[-1]
    direct = children(body) if body.get("kind") == "CompoundStmt" else [body]
    uses = [x for x in walk(body) if x.get("referencedDecl", {}).get("id") == owner]
    if len(uses) != 1:
        return None
    for x in walk(body):
        if writes_to(x, {index}) or x.get("kind") in (
            "BreakStmt",
            "ContinueStmt",
            "ReturnStmt",
            "GotoStmt",
            "LabelStmt",
            "SwitchStmt",
        ):
            return None
    for statement in direct:
        if statement.get("opcode") != "=":
            continue
        lhs = strip(children(statement)[0])
        if lhs.get("kind") == "ArraySubscriptExpr":
            base, subscript = children(lhs)
            if ref(base).get("id") == owner and ref(subscript).get("id") == index:
                return statement["id"]
    return None


def sequential_fill(ctx, statement, following):
    """Return the allocation, store and size only if every element is written.

    Match malloc(n * sizeof(T)) and a single direct p[i] = value in a
    counted loop. The allocation cannot be read or aliased before that
    write, and neither the counter nor the bound may be changed indirectly.
    """
    if len(children(statement)) != 1 or ctx.unit.symbol("malloc") in ctx.program.functions:
        return None
    var = children(statement)[0]
    key = var.get("id")
    if key not in ctx.owners or not var.get("init") or var.get("storageClass"):
        return None
    info = allocation(ctx, children(var)[0])
    if not info or info[0] != "malloc" or len(info[1]) != 1:
        return None
    product = strip(info[1][0])
    if product.get("opcode") != "*" or len(children(product)) != 2:
        return None
    length, size = map(strip, children(product))
    if length.get("name") == "sizeof":
        length, size = size, length
    limit = bound(length)
    if not limit or size.get("name") != "sizeof":
        return None
    count = ref(length).get("id")
    if count in ctx.address_taken or count in ctx.unit.globals:
        return None
    t = ctx.types.of(var)
    if t.tag != "ptr" or not t.item.numeric:
        return None
    measured = (
        ctx.types.parse(size["argType"]["qualType"])
        if "argType" in size
        else ctx.types.of(children(size)[0])
    )
    if measured.plain() != t.item.plain():
        return None
    for line in following:
        if any(
            (count and writes_to(x, {count})) or x.get("kind") in ("GotoStmt", "LabelStmt")
            for x in walk(line)
        ):
            return None
        uses = [x for x in walk(line) if x.get("referencedDecl", {}).get("id") == key]
        if not uses:
            continue
        if line.get("kind") == "IfStmt" and len(children(line)) == 2:
            test, arm = children(line)
            if (
                test.get("opcode") == "!"
                and ref(children(test)[0]).get("id") == key
                and arm.get("kind") == "ReturnStmt"
                and len(uses) == 1
            ):
                continue
        if line.get("kind") != "ForStmt" or len(uses) != 1:
            return None
        index = loop_index(line, limit)
        if not index or index in ctx.address_taken or index in ctx.unit.globals:
            return None
        store = first_store(line, index, key)
        if store:
            return key, store, length
        return None
    return None


def zeroes_record(unit, fn, t):
    """Check a void initializer's entire body, including fixed-size array loops."""
    from .model import ident

    fields = dict(unit.types.fields(t))
    arg = children(fn, "ParmVarDecl")[0]["id"]
    for line in children(children(fn, "CompoundStmt")[0]):
        index = None
        if line.get("kind") == "ForStmt":
            start, _, test, _, body = children(line)
            if start.get("kind") != "DeclStmt" or test.get("opcode") != "<":
                return False
            limit = bound(children(test)[1], fixed=True)
            if not limit or limit[0] != "number" or int(limit[1]) > 2147483647:
                return False
            index = loop_index(line, limit, fixed=True)
            if not index:
                return False
            if body.get("kind") == "CompoundStmt" and len(children(body)) == 1:
                body = children(body)[0]
            line = body
        if line.get("opcode") != "=":
            return False
        dest, value = map(strip, children(line))
        if value.get("kind") != "IntegerLiteral" or value.get("value") != "0":
            return False
        if index:
            if dest.get("kind") != "ArraySubscriptExpr":
                return False
            dest, sub = map(strip, children(dest))
            if ref(sub).get("id") != index:
                return False
        if dest.get("kind") != "MemberExpr" or not dest.get("isArrow"):
            return False
        if ref(children(dest)[0]).get("id") != arg:
            return False
        field = fields.pop(ident(dest["name"]), None)
        if not field:
            return False
        if index:
            if field.tag != "array" or field.length != int(limit[1]):
                return False
            field = field.item
        if not field.numeric:
            return False
    return not fields


def record_initializer(ctx, var, following):
    """Fold a fully checked zeroing call only at the first use of a fresh local."""
    if var.get("init") or var.get("storageClass") or var.get("kind") != "VarDecl":
        return None
    t = ctx.types.of(var)
    if t.tag not in ctx.types.records:
        return None
    for line in following:
        if not any(x.get("referencedDecl", {}).get("id") == var["id"] for x in walk(line)):
            continue
        if line.get("kind") != "CallExpr" or len(children(line)) != 2:
            return None
        target, address = children(line)
        callee = ref(target)
        address = strip(address)
        if (
            callee.get("kind") != "FunctionDecl"
            or address.get("opcode") != "&"
            or ref(children(address)[0]).get("id") != var["id"]
        ):
            return None
        key = ctx.unit.symbol(callee["name"])
        sig = ctx.program.signatures.get(key)
        if (
            not sig
            or sig.result.tag != "()"
            or len(sig.params) != 1
            or sig.params[0].tag != "ptr"
            or sig.params[0].item != t
        ):
            return None
        unit, fn = ctx.program.functions[key]
        if zeroes_record(unit, fn, t) and unit.types.fields(t) == ctx.types.fields(t):
            return line["id"], callee["name"]
        return None
    return None
