"""Lower one typed C function. All emitted memory operations use safe borrows."""

import math
import re
from dataclasses import replace

from . import callbacks, initialization, library, nodes, storage
from .c import Rejected, common
from .model import (
    INT,
    CursorGroup,
    Type,
    children,
    fail,
    has_side_effects,
    ident,
    is_null,
    rebind_sites,
    ref,
    strip,
    walk,
)
from .values import Pointer, arithmetic, cast, receiver, scalar, string_array, truth


class Lower:
    def __init__(self, program, unit):
        self.program = program
        self.unit = unit
        self.types = unit.types.scope()
        self.names = {}
        self.locals = {}
        self.used = set(program.functions)
        self.pointers = {}
        self.indirect = {}
        self.owners = {}
        self.allocation_errors = set()
        self.owned_buffers = set()
        self.address_taken = set()
        self.reservations = {}
        self.pushes = {}
        self.initializers = {}
        self.rebindings = set()
        self.params = []
        self.argv = None
        self.sort_inputs = set()
        self.signature = None
        self.breaks = []
        self.continues = []
        self.labels = {}
        self.serial = 0

    def fresh(self, prefix):
        self.serial += 1
        return f"c_{prefix}_{self.serial}"

    def binding(self, n):
        key = n["id"]
        if key not in self.names:
            var = ident(n["name"]) if n.get("name") else self.fresh("unused")
            if var in self.used:
                var = self.fresh("local") + "_" + var
            self.names[key] = var
            self.used.add(var)
        return self.names[key]

    def warn(self, message, repair=False):
        self.program.warn(f"{self.unit.path}: {message}", repair)

    def function(self, key, n, shared=()):
        self.signature = sig = self.program.signatures[key]
        body = children(n, "CompoundStmt")[0]
        self.rebindings = rebind_sites(body)
        self.stable_rows = storage.stable_row_parameters(n, sig)
        changed = set()
        for x in walk(body):
            if x.get("kind") == "UnaryOperator" and x.get("opcode") == "&":
                item = ref(x["inner"][0])
                if item.get("id"):
                    self.address_taken.add(item["id"])
            if (
                x.get("opcode") in ("=", "++", "--", "&")
                or x.get("kind") == "CompoundAssignOperator"
            ):
                changed.add(ref(x["inner"][0]).get("id"))
            if (
                x.get("kind") == "VarDecl"
                and x.get("init")
                and storage.allocation(self, x["inner"][0])
            ):
                self.owners[x["id"]] = self.fresh("buffer")
            if x.get("opcode") == "=" and storage.allocation(self, x["inner"][1]):
                target = ref(x["inner"][0])
                if target.get("kind") == "VarDecl":
                    self.owners[target["id"]] = self.fresh("buffer")
        params, preamble = [], []
        if key == "c_entry" and sig.params:
            if (
                len(sig.params) != 2
                or sig.params[0].tag != "i32"
                or sig.params[1].tag != "ptr"
                or sig.params[1].item.tag != "ptr"
                or sig.params[1].item.item.tag != "i8"
            ):
                fail(n, "unsupported main signature")
        for i, arg in enumerate(children(n, "ParmVarDecl")):
            var = self.binding(arg)
            t = callbacks.parameter(self.program, key, i, sig.borrow_type(i))
            if key in self.program.comparisons:
                self.sort_inputs.add(arg["id"])
            self.locals[arg.get("name")] = (var, t, arg["id"])
            if key == "c_entry" and i == 1:
                self.argv = arg["id"]
                self.params.append(var)
                params.append(f"{var}: &mut [Vec<i8>]")
                continue
            if self.types.is_node(t):
                self.params.append(var)
                params.append(f"mut {var}: Option<CNodeId>")
                self.pointers[arg["id"]] = nodes.pointer(t.item, var)
                continue
            param = t.rust
            if t.tag == "callback":
                self.program.warn(
                    "Callback parameters are optional safe function values with bounded borrows."
                )
            if t.tag == "ptr" and t.item.tag == "()":
                self.program.warn(
                    "Opaque C contexts become byte slices. Only pass them to compatible safe callbacks."
                )
            self.params.append(var)
            if sig.consumes == i:
                self.warn(f"{n['name']} consumes the optional vector {var} by value")
                pos = self.fresh("position")
                params.append(f"{var}: Option<Vec<{t.item.rust}>>")
                preamble.append(
                    f"let (mut {var}, mut {pos}) = match {var} {{ "
                    "Some(c_data) => (c_data, Some(0usize)), None => (Vec::new(), None) };"
                )
                self.pointers[arg["id"]] = Pointer(var, t.item, pos)
                self.owned_buffers.add(var)
                continue
            group_id = next((j for j, group in enumerate(shared) if i in group.slots), None)
            if group_id is not None:
                base = self.params[i] = f"c_shared_{group_id}"
                if i in shared[group_id].indirect:
                    self.indirect[arg["id"]] = Pointer(base, t.item.item, f"(*{var})")
                    params.append(f"{var}: &mut Option<usize>")
                else:
                    self.pointers[arg["id"]] = Pointer(base, t.item, var)
                    params.append(f"mut {var}: Option<usize>")
                continue
            if t.tag == "ptr":
                pos = ""
                if i in sig.nullable:
                    param = f"Option<{param}>"
                    pos = self.fresh("position")
                    empty = "&[][..]" if t.item.const else "&mut [][..]"
                    preamble.append(
                        f"let ({var}, mut {pos}) = match {var} {{ Some(c_buf) => "
                        f"(c_buf, Some(0usize)), None => ({empty}, None) }};"
                    )
                elif arg["id"] in changed:
                    pos = self.fresh("position")
                    preamble.append(f"let mut {pos} = Some(0usize);")
                self.pointers[arg["id"]] = Pointer(var, t.item, pos)
            elif arg["id"] in changed or t.tag in self.types.records:
                var = "mut " + var
            params.append(f"{var}: {param}")
        for j, group in enumerate(shared):
            param = group.parameter(sig, group.backing(sig))
            params.append(f"c_shared_{j}: {param.rust}")
        if key in self.program.stateful:
            params.append("c_state: &mut CState")
        if sig.storage == "node":
            ret = "Option<CNodeId>"
        elif sig.storage == "literal":
            ret = "Option<&'static [i8]>"
            self.warn(f"{n['name']} returns an optional read-only string literal")
        elif sig.storage == "owned":
            ret = f"Option<Vec<{storage.owned_element(self.types, sig.result.item)}>>"
            self.warn(f"{n['name']} transfers ownership of an optional vector")
        elif sig.storage == "mixed":
            self.program.helper("result")
            ret = f"Option<CBufferResult<{storage.owned_element(self.types, sig.result.item)}>>"
            self.warn(
                f"{n['name']} returns null, an offset into {self.params[sig.origin]}, "
                "or an owned vector. Match the CBufferResult variant before use."
            )
        elif sig.result.tag == "ptr":
            ret = "Option<usize>"
            origin = sig.storage or self.params[sig.origin]
            if not shared:
                self.warn(f"{n['name']} returns an optional element offset into {origin}")
        else:
            ret = sig.result.rust
        if any(p.tag == "ptr" for p in sig.params):
            self.program.warn(
                "Pointer parameters become bounded slices. Writable slices must be disjoint."
            )
        result = self.sequence(children(body))
        if key == "c_entry" and (not children(body) or children(body)[-1]["kind"] != "ReturnStmt"):
            result += "\n0i32"
        prefix = (
            "pub "
            if n.get("storageClass") != "static"
            or not self.program.options.project
            or n["name"] in self.program.options.functions
            else ""
        )
        if shared:
            prefix = ""
            key = self.program.shared_calls[key, shared]
        return (
            f"{prefix}fn {key}({', '.join(params)}) -> {ret} {{\n"
            + "\n".join(preamble + [result])
            + "\n}"
        )

    def val(self, n):
        return scalar(self.expr(n))

    def ptr(self, n):
        p = self.expr(n)
        if not isinstance(p, Pointer):
            fail(n, "expected pointer to bounded storage")
        return p

    def read_buffer(self, n):
        """Keep an owned string temporary alive for one library call.

        This expression must be consumed immediately. It may never be stored
        as a cursor base or substituted multiple times.
        """
        source = strip(n)
        if source.get("kind") == "CallExpr":
            obj = ref(source["inner"][0])
            if obj.get("kind") == "FunctionDecl":
                signature = self.program.signatures.get(self.unit.symbol(obj["name"]))
                if signature and signature.storage in ("owned", "literal"):
                    value = self.call(source, transfer=True)
                    return f'&({value}).expect("missing returned buffer")[..]'
        return self.ptr(n).borrow()

    def condition(self, n):
        node = strip(n, ("ParenExpr",))
        op = node.get("opcode")
        if op in ("&&", "||"):
            a, b = children(node)
            return f"({self.condition(a)} {op} {self.condition(b)})"
        if op == "!":
            return f"(!{self.condition(node['inner'][0])})"
        if node["kind"] == "IntegerLiteral":
            return "true" if int(node["value"]) else "false"
        if op in ("==", "!=", "<", "<=", ">", ">="):
            a, b = children(node)
            if op in ("==", "!=") and (is_null(a) or is_null(b)):
                value = b if is_null(a) else a
                other = self.expr(value)
                value_code = other.option if isinstance(other, Pointer) else other
                method = "is_none" if op == "==" else "is_some"
                return f"{receiver(value_code)}.{method}()"
            if self.types.of(a).tag not in ("ptr", "callback"):
                return f"({self.val(a)} {op} {self.val(b)})"
        return truth(self.expr(n), self.types.of(n))

    def expr(self, n):
        k = n["kind"]
        args = children(n)
        if k in ("ParenExpr", "PredefinedExpr", "ConstantExpr"):
            return self.expr(args[0])
        if k == "DeclRefExpr":
            obj = n["referencedDecl"]
            key = obj["id"]
            if key in self.types.constants:
                return f"({self.types.constants[key]}{self.types.of(n).rust})"
            if key in self.unit.globals:
                if not self.signature:
                    fail(n, "global initializer depends on persistent storage")
                place = "c_state." + self.unit.globals[key]
                if self.types.of(n).tag == "ptr":
                    return Pointer(place, self.types.of(n).item)
                return place
            if key in self.pointers:
                return self.pointers[key]
            if key in self.indirect:
                fail(n, "only direct dereference of a borrowed cursor is supported")
            if key in self.names:
                return self.names[key]
            fail(n, "unknown binding " + obj["name"])
        if k == "CallExpr":
            return self.call(n)
        if k in ("IntegerLiteral", "CharacterLiteral"):
            return str(int(n["value"])) + self.types.of(n).rust
        if k == "FloatingLiteral":
            number = float(n["value"])
            if not math.isfinite(number):
                fail(n, "non-finite literal")
            return repr(number) + self.types.of(n).rust
        if k == "StringLiteral":
            return string_array(n, self.types.of(n))
        if k in ("ImplicitCastExpr", "CStyleCastExpr"):
            target = self.types.of(n)
            kind = n["castKind"]
            if kind == "NullToPointer":
                if target.tag == "callback":
                    return "None"
                return Pointer("", target.item, "None", node=self.types.is_node(target))
            if kind == "ArrayToPointerDecay":
                if has_side_effects(args[0]):
                    fail(n, "array selection with side effects needs a named cursor")
                item = target.item
                if strip(args[0]).get("kind") == "StringLiteral":
                    item = replace(item, const=True)
                return Pointer(self.val(args[0]), item)
            if kind == "FunctionToPointerDecay":
                return callbacks.reference(self, args[0])
            code = self.expr(args[0])
            if kind == "LValueToRValue":
                return code
            # qsort gives the comparator read-only elements. C often spells
            # a read as *(int *)a. Preserve the read-only borrow through it.
            if (
                target.tag == "ptr"
                and ref(args[0]).get("id") in self.sort_inputs
                and target.item.tag != "()"
            ):
                target = replace(target, item=replace(target.item, const=True))
            return cast(code, self.types.of(args[0]), target)
        if k == "ArraySubscriptExpr":
            a, b = args
            if self.types.is_node(self.types.of(n)):
                return nodes.pointer(
                    self.types.of(n).item, f"({nodes.subscript(self, n)}).optional()"
                )
            if self.argv and ref(a).get("id") == self.argv:
                var = self.names[self.argv]
                if has_side_effects(b):
                    fail(b, "argv selection with side effects needs a named index")
                base = f"{var}[({self.val(b)}) as usize]"
                # Every real argument contains its final NUL. A separate
                # zero-length vector is the argv[argc] null sentinel.
                return Pointer(
                    base,
                    self.types.of(n).item,
                    f"if {base}.is_empty() {{ None }} else {{ Some(0usize) }}",
                )
            row = storage.row_place(self, n)
            if row:
                return storage.row_pointer(self, n, row)
            if self.types.of(a).tag != "ptr":
                a, b = b, a
            if self.types.of(n).numeric and strip(a).get("kind") == "ArraySubscriptExpr":
                slot = storage.row_place(self, a)
                if slot:
                    # Immediate double indexing uses the row expression once,
                    # even if the subscript contains a function call.
                    return f'({slot}).as_mut().expect("missing C row")[({self.val(b)}) as usize]'
            return self.ptr(a).element(self.val(b))
        if k == "MemberExpr":
            if n.get("isArrow") and self.types.of(n).numeric:
                base = strip(args[0])
                info = storage.allocation(self, base)
                if base["kind"] == "CallExpr" and info and info[0] == "owned":
                    data = self.call(base, transfer=True)
                    return f'({data}).expect("missing returned record")[0].{ident(n["name"])}'
            place = nodes.member(self, n)
            if self.types.is_node(self.types.of(n)):
                return nodes.pointer(self.types.of(n).item, f"({place}).optional()")
            return place
        if k == "UnaryExprOrTypeTraitExpr":
            t = (
                self.types.parse(n["argType"]["qualType"])
                if "argType" in n
                else self.types.of(args[0])
            )
            if t.tag == "vla":
                element = t.item
                while element.tag == "vla":
                    element = element.item
                if n["name"] == "alignof":
                    return f"(std::mem::align_of::<{element.rust}>() as u64)"
                if n["name"] != "sizeof" or not args:
                    fail(n, "unsupported variable-length size query")
                if "argType" in n:
                    if t.item.tag == "vla" or len(args) != 1:
                        fail(n, "multidimensional array type needs a named instance")
                    count = self.vla_count(self.val(args[0]))
                else:
                    base = self.val(args[0])
                    count = f"({base}).len()"
                    if t.item.tag == "vla":
                        if has_side_effects(args[0]) or t.item.item.tag == "vla":
                            fail(n, "matrix size requires a stable two-dimensional array")
                        count += f'.checked_mul(({base})[0].len()).expect("array size overflow")'
                return (
                    f"(({count}) as u64).checked_mul(std::mem::size_of::<{element.rust}>() as u64)"
                    '.expect("variable-length array size overflow")'
                )
            if t.contains_pointer:
                size = 8
                while t.tag == "array" and n["name"] == "sizeof":
                    size *= t.length
                    t = t.item
                return f"{size}u64"
            if t.tag == "()" or n["name"] not in ("sizeof", "alignof"):
                fail(n, "unsupported size query")
            op = "size_of" if n["name"] == "sizeof" else "align_of"
            return f"(std::mem::{op}::<{t.rust}>() as u64)"
        if k == "UnaryOperator":
            return self.unary(n, args[0])
        if k == "CompoundAssignOperator" or k == "BinaryOperator" and n["opcode"] == "=":
            return self.update(n, args[0], n["opcode"][:-1], args[1])
        if k == "BinaryOperator":
            return self.binary(n, *args)
        if k == "ConditionalOperator":
            cond, a, b = args
            test = self.condition(cond)
            left, right = self.expr(a), self.expr(b)
            if isinstance(left, Pointer) and isinstance(right, Pointer):
                base = self.same_base(left, right)
                return replace(
                    base, position=f"(if {test} {{ {left.option} }} else {{ {right.option} }})"
                )
            return f"(if {test} {{ {scalar(left)} }} else {{ {scalar(right)} }})"
        if k == "InitListExpr":
            return self.aggregate(n, self.types.of(n))
        if k == "ImplicitValueInitExpr":
            return self.types.zero(self.types.of(n))
        if k == "CompoundLiteralExpr":
            return self.expr(args[0])
        if k == "StmtExpr":
            stmts = children(args[0])
            if self.types.of(n).tag == "()":
                return self.block(args[0])
            return "{" + self.sequence(stmts[:-1]) + "\n" + self.val(stmts[-1]) + "}"
        fail(n, "unsupported expression " + k)

    def unary(self, n, arg):
        op = n["opcode"]
        if op in ("++", "--"):
            return self.update(n, arg, op[0], None)
        if op == "&":
            target = strip(arg)
            if target.get("opcode") == "*":
                return self.ptr(target["inner"][0])
            if target["kind"] == "ArraySubscriptExpr":
                base, offset = children(target)
                return self.ptr(base).shifted(self.val(offset))
            if target["kind"] not in ("DeclRefExpr", "MemberExpr"):
                fail(n, "address of temporary")
            if has_side_effects(arg):
                fail(n, "address selection with side effects needs a named cursor")
            return Pointer(self.val(arg), self.types.of(arg), scalar=True)
        if op == "*":
            slot = self.indirect.get(ref(arg).get("id"))
            if slot:
                return slot
            row = storage.row_place(self, n)
            if row:
                return storage.row_pointer(self, n, row)
            return self.ptr(arg).element()
        if op == "!":
            return f"((!{self.condition(arg)}) as i32)"
        if op in ("+", "__extension__"):
            return self.expr(arg)
        v = self.val(arg)
        if op == "~":
            return f"(!{v})"
        if op == "-":
            t = self.types.of(n)
            if t.tag.startswith("u"):
                return f"({v}).wrapping_neg()"
            if (
                t.floating
                or arg.get("kind") == "IntegerLiteral"
                and int(arg["value"]) <= (1 << (int(t.tag[1:]) - 1))
            ):
                return f"(-{v})"
            return f'({v}).checked_neg().expect("signed C overflow")'
        fail(n, "unsupported unary " + op)

    def same_base(self, left, right):
        if left.base and right.base and (left.base != right.base or left.scalar != right.scalar):
            raise Rejected("pointers have different storage origins")
        return left if left.base else right

    def constrain_origin(self, expr, pointer, other):
        """A cursor initially NULL can carry a nonzero offset around a loop."""
        if pointer.base or pointer.position == "None":
            return
        value = strip(expr)
        while value.get("opcode") == ",":
            value = strip(children(value)[1])
        if (
            is_null(expr)
            or is_null(value)
            or value.get("kind") == "IntegerLiteral"
            and value.get("value") == "0"
        ):
            return
        key = ref(expr).get("id")
        if (
            not other.base
            or other.row
            or other.node
            or key not in self.pointers
            or self.pointers[key] != pointer
            or pointer.item.plain() != other.item.plain()
            or other.item.const
            and not pointer.item.const
        ):
            fail(expr, "cannot compare cursors with unknown storage origins")
        other.check_capture()
        # Subsequent assignments on a back edge must agree with this origin.
        self.pointers[key] = replace(pointer, base=other.base, scalar=other.scalar)

    def binary(self, n, a, b):
        op = n["opcode"]
        if op in ("&&", "||"):
            return f"(({self.condition(a)} {op} {self.condition(b)}) as i32)"
        if op == ",":
            left = self.statement(a)
            right = self.expr(b)
            if isinstance(right, Pointer):
                return replace(right, position=f"{{ {left} {right.option} }}")
            return f"{{ {left} {right} }}"
        if op in ("==", "!=") and self.types.of(a).tag == "callback":
            if not (is_null(a) or is_null(b)):
                fail(n, "comparison of callback identity needs review")
            method = "is_none" if op == "==" else "is_some"
            value = self.val(b if is_null(a) else a)
            return f"(({value}).{method}() as i32)"
        left, right = self.expr(a), self.expr(b)
        if isinstance(left, Pointer) or isinstance(right, Pointer):
            if isinstance(left, Pointer) and isinstance(right, Pointer):
                if left.position != "None" and right.position != "None":
                    self.constrain_origin(a, left, right)
                    self.constrain_origin(b, right, left)
                if (
                    op in ("==", "!=")
                    and left.base != right.base
                    and left.base in self.params
                    and right.base in self.params
                    and left.item.plain() == right.item.plain()
                    and left.item.numeric
                    and not left.scalar
                    and not right.scalar
                ):
                    self.warn(
                        "Equality across separate slices requires non-null cursors to point to live elements."
                    )
                    negate = "!" if op == "!=" else ""
                    return (
                        f"({negate}(match ({left.option}, {right.option}) {{ "
                        f"(Some(c_a), Some(c_b)) => std::ptr::eq(&{left.base}[c_a], &{right.base}[c_b]), "
                        "(None, None) => true, _ => false, }) as i32)"
                    )
                self.same_base(left, right)
                if (left.node or right.node) and op not in ("==", "!="):
                    fail(n, "node identifiers cannot be ordered or subtracted")
                if op == "-":
                    return f"(({left.index} as i64) - ({right.index} as i64))"
                if op in ("==", "!="):
                    return f"(({left.option} {op} {right.option}) as i32)"
                if op in ("<", "<=", ">", ">="):
                    return f"(({left.index} {op} {right.index}) as i32)"
            elif op == "+" or op == "-" and isinstance(left, Pointer):
                if isinstance(right, Pointer):
                    left, right = right, left
                return left.shifted(right, op)
            fail(n, "invalid pointer arithmetic")
        if op in ("==", "!=", "<", "<=", ">", ">="):
            return f"(({left} {op} {right}) as i32)"
        return arithmetic(op, left, right, self.types.of(n))

    def update(self, n, lhs, op, rhs, discard=False):
        t = self.types.of(lhs)
        if self.types.is_node(t):
            if op or not rhs:
                fail(n, "individual heap nodes cannot use pointer arithmetic")
            result = nodes.assign(self, lhs, rhs)
            return result.option if discard else result
        info = storage.allocation(self, rhs) if rhs else None
        if info:
            target = ref(lhs)
            if target.get("id") not in self.owners or op:
                fail(n, "allocation assigned to a non-owner")
            old = self.pointers.get(target["id"])
            if n["id"] not in self.rebindings and (not old or old.base or self.continues):
                fail(n, "conditional allocation can leave live aliases to an earlier buffer")
            value = storage.allocate(self, target, info)
        else:
            value = self.expr(rhs) if rhs else "1i32"
        postfix = n.get("isPostfix")
        if t.tag == "ptr":
            key = ref(lhs).get("id")
            slot = self.cursor_slot(lhs)
            if key not in self.pointers and not slot:
                fail(n, "assignment requires a local pointer")
            old = slot or self.pointers[key]
            if op:
                if op not in ("+", "-"):
                    fail(n, "unsupported pointer update")
                value = old.shifted(scalar(value), op)
            if not isinstance(value, Pointer):
                fail(n, "expected pointer assignment")
            value.check_capture()
            if (
                n["id"] in self.rebindings
                and old.base
                and value.base
                and old.base != value.base
                and (key not in self.owners or info or value.base in self.owned_buffers)
            ):
                origin = value
            else:
                origin = self.same_base(old, value)
            pos = old.position
            if not pos:
                fail(n, "pointer is not an assignable cursor")
            if not slot:
                self.pointers[key] = replace(origin, position=pos)
            if discard:
                return f"{pos} = {value.option}"
            code = (
                f"{{ let c_old = {pos}; {pos} = {value.option}; c_old }}"
                if postfix
                else f"{{ {pos} = {value.option}; {pos} }}"
            )
            return replace(origin, position=code)
        target = self.val(lhs)
        if not op:
            return f"{{ let c_value = {scalar(value)}; {target} = c_value; c_value }}"
        if rhs:
            computation = self.types.parse(n["computeResultType"]["qualType"])
        else:
            computation = INT if t.tag in ("i8", "i16", "u8", "u16", "bool") else t.plain()
            value = cast(value, INT, computation)
        if (
            discard
            and not has_side_effects(lhs)
            and (not rhs or not has_side_effects(rhs))
            and len(target) < 50
            and "let " not in target
        ):
            old = cast(target, t, computation)
            result = cast(arithmetic(op, old, scalar(value), computation), computation, t)
            return f"{target} = {result}"
        old = cast("c_old", t, computation)
        new = cast(arithmetic(op, old, "c_rhs", computation), computation, t)
        return (
            f"{{ let c_rhs = {scalar(value)}; let c_place = &mut {target}; let c_old = *c_place; "
            f"*c_place = {new}; " + ("c_old" if postfix else "*c_place") + " }"
        )

    def cursor_slot(self, node):
        lhs = strip(node)
        if lhs.get("kind") == "UnaryOperator" and lhs.get("opcode") == "*":
            return self.indirect.get(ref(children(lhs)[0]).get("id"))
        return None

    def call(self, n, discard=False, transfer=False):
        callee, *args = children(n)
        obj = ref(callee)
        if obj.get("kind") != "FunctionDecl":
            return callbacks.call(self, n)
        key = self.unit.symbol(obj["name"])
        if key not in self.program.functions:
            return library.call(self, n, obj["name"], args, discard)
        sig = self.program.signatures[key]
        if len(args) != len(sig.params) or self.types.of(n).plain() != sig.result.plain():
            fail(n, f"conflicting signature for {key}")
        values = []
        pointers = {}
        bases = {}
        indirect = set()
        # Evaluate value arguments before taking any mutable borrows. C allows
        # this order; Clang diagnostics reject unsequenced modifications.
        setup = []
        for i, (arg, t) in enumerate(zip(args, sig.params)):
            actual = self.types.of(arg)
            if actual.plain() != t.plain():
                fail(n, f"conflicting argument {i + 1} for {key}")
            if self.types.is_node(t):
                values.append(nodes.value(self.ptr(arg), t.item))
                continue
            if sig.consumes == i:
                p = self.ptr(arg)
                if not p.base and is_null(arg):
                    values.append(f"{{ let _ = {p.option}; None }}")
                    continue
                if ref(arg).get("id") not in self.pointers or p.base not in self.owned_buffers:
                    fail(arg, f"{key} requires a named owned allocation")
                values.append(
                    f"match {p.option} {{ Some(0) => Some({p.base}), None => None, "
                    'Some(_) => panic!("transfer of interior pointer") }'
                )
                continue
            if t.tag == "ptr":
                # A borrow may add const for this call. A returned offset
                # retains the original buffer's permissions at the caller.
                actual_arg = arg
                if arg.get("castKind") == "NoOp" and t.item.const:
                    actual_arg = arg["inner"][0]
                if (
                    sig.borrow_type(i).item.const
                    and strip(actual_arg).get("kind") == "ArraySubscriptExpr"
                ):
                    place = storage.row_place(self, actual_arg, readonly=True)
                    if place:
                        if sig.origin == i:
                            fail(arg, "bind the row locally before returning an offset into it")
                        row = f"({place}).as_deref()"
                        values.append(
                            row if i in sig.nullable else row + '.expect("missing C row")'
                        )
                        continue
                value = strip(actual_arg, ("ImplicitCastExpr", "ParenExpr", "CStyleCastExpr"))
                if t.item.tag == "ptr" and value.get("opcode") == "&":
                    cursor = children(value)[0]
                    p = self.pointers.get(ref(cursor).get("id"))
                    if (
                        not p
                        or not p.base
                        or not p.position
                        or p.node
                        or p.row
                        or self.types.of(cursor) != t.item
                        or p.item.plain() != t.item.item.plain()
                    ):
                        fail(arg, "expected a named cursor with a known storage origin")
                    indirect.add(i)
                else:
                    p = self.ptr(actual_arg)
                pointers[i] = p
                if p.base:
                    bases.setdefault(p.base, []).append(i)
                values.append("")
            else:
                value = self.val(arg)
                if (key in self.program.stateful or any(x.tag == "ptr" for x in sig.params)) and (
                    "[" in value or "c_state" in value or has_side_effects(arg)
                ):
                    tmp = self.fresh("argument")
                    expected = callbacks.parameter(self.program, key, i, t).rust
                    setup.append(f"let {tmp}: {expected} = {value};")
                    value = tmp
                values.append(value)
        # An interior pointer must retain its prefix: a callee can legally
        # index backwards. Aliased arguments share one backing borrow as well.
        groups = []
        for ids in bases.values():
            aliases = len(ids) > 1 and any(not sig.borrow_type(i).item.const for i in ids)
            if aliases or any(pointers[i].position for i in ids):
                groups.append(CursorGroup(tuple(ids), frozenset(indirect.intersection(ids))))
                if aliases:
                    self.program.warn(
                        f"{key}: passed one backing slice with separate cursors for aliased arguments"
                    )
        for group in groups:
            root = pointers[group.slots[0]]
            if any(
                pointers[i].scalar != root.scalar or pointers[i].item.plain() != root.item.plain()
                for i in group.slots
            ):
                fail(n, "ambiguous element type in overlapping call")
            index = group.backing(sig)
            mutable = not group.parameter(sig, index).item.const
            for i in group.slots:
                values[i] = ("&mut " if i in group.indirect else "") + pointers[i].option
            values.append(replace(pointers[index], position="").borrow(mutable))
        for i, p in pointers.items():
            if not values[i]:
                values[i] = p.borrow(not sig.borrow_type(i).item.const, i in sig.nullable)
        target = self.program.require(key, tuple(groups))
        if key in self.program.stateful:
            values.append("c_state")
        code = f"{target}({', '.join(values)})"
        if setup:
            code = "{ " + " ".join(setup) + " " + code + " }"
        if sig.storage == "node":
            return nodes.pointer(sig.result.item, code)
        if sig.storage == "mixed":
            if discard:
                return code
            fail(n, "choose between the borrowed and owned buffer result at the call site")
        if sig.storage in ("owned", "literal"):
            if transfer or discard:
                return code
            fail(n, "bind the returned buffer to a local variable before using it")
        if sig.storage:
            return Pointer(sig.storage, sig.result.item, code)
        if sig.origin is not None:
            return replace(pointers[sig.origin], position=code)
        return code

    def aggregate(self, n, t):
        args = children(n)
        if t.tag == "array":
            if "array_filler" in n:
                args = n["array_filler"][1:]
            if len(args) > t.length:
                fail(n, "array initializer is too long")
            values = [self.val(x) for x in args]
            if len(values) == t.length:
                return "[" + ", ".join(values) + "]"
            base = self.types.zero(t)
            if not values:
                return base
            assignments = " ".join(f"c_array[{i}] = {v};" for i, v in enumerate(values))
            return f"{{ let mut c_array = {base}; {assignments} c_array }}"
        if t.tag in self.types.records:
            fields = self.types.fields(t)
            if len(args) != len(fields):
                fail(n, "incomplete record initializer")
            return (
                t.tag
                + " { "
                + ", ".join(f"{k}: {self.val(x)}" for (k, _), x in zip(fields, args))
                + " }"
            )
        if t.numeric and len(args) <= 1:
            return self.val(args[0]) if args else self.types.zero(t)
        fail(n, "unsupported aggregate initializer")

    def initializer(self, n, t):
        if n.get("init"):
            expr = next((x for x in children(n) if not x["kind"].endswith("Attr")), None)
            if expr is None:
                fail(n, "missing initializer")
            if expr["kind"] == "StringLiteral":
                return string_array(expr, t)
            return self.val(expr)
        return self.types.zero(t)

    def vla_count(self, code):
        return (
            f'{{ let c_count = usize::try_from({code}).expect("invalid C array bound"); '
            'assert!(c_count > 0, "zero C array bound"); c_count }'
        )

    def array_bound(self, n, text):
        # Clang's JSON carries the declaration bound only in its type spelling.
        # Lower a small grammar of side-effect-free terms, never raw source.
        def term(token):
            if token.isdigit() and int(token) <= 2147483647:
                return token + "i32", INT
            name = token.removeprefix("*")
            if name not in self.locals:
                fail(n, "variable-length array needs a known local bound")
            value, t, key = self.locals[name]
            if token.startswith("*"):
                if t.tag != "ptr" or key not in self.pointers:
                    fail(n, "array bound requires a known pointer")
                value, t = self.pointers[key].element(), t.item
            if not t.numeric or t.floating or t.tag == "bool":
                fail(n, "variable-length array bound must be an integer")
            return value, t.plain()

        atom = r"(?:\*?[a-zA-Z_]\w*|0|[1-9]\d*)"
        match = re.fullmatch(rf"({atom})(?: ([-+*]) ({atom}))?", text, re.ASCII)
        if not match:
            fail(n, "unsupported variable-length array expression")
        value, left = term(match[1])
        if match[2]:
            other, right = term(match[3])
            result = Type(common(left.tag, right.tag))
            value = arithmetic(
                match[2], cast(value, left, result), cast(other, right, result), result
            )
        return self.vla_count(value)

    def declaration(self, n):
        if n["kind"] in ("StaticAssertDecl", "EmptyDecl"):
            return ""
        if n["kind"] in ("TypedefDecl", "EnumDecl", "RecordDecl"):
            if n["kind"] == "RecordDecl":
                fail(n, "block-scoped record requires a separate type")
            if n["kind"] == "TypedefDecl" and "[" in n["type"]["qualType"]:
                fail(n, "block array typedef requires a separate type")
            self.types.declare(n)
            return ""
        if n["kind"] != "VarDecl" or n.get("storageClass") == "extern":
            fail(n, "unsupported local declaration")
        if n["id"] in self.unit.globals:
            return ""
        if any(a["kind"].endswith("Attr") and a["kind"] != "UnusedAttr" for a in children(n)):
            fail(n, "local attributes require review")
        t = self.types.of(n)
        var = self.binding(n)
        if t.tag == "vla":
            if n.get("init") or t.item.tag == "vla" and t.item.item.tag == "vla":
                fail(n, "expected an uninitialized one- or two-dimensional variable-length array")
            count = self.array_bound(n, t.length)
            if t.item.tag == "vla":
                cols = self.array_bound(n, t.item.length)
                initial = f"vec![{self.types.zero(t.item.item)}; {cols}]"
            else:
                initial = self.types.zero(t.item)
            self.locals[n["name"]] = (var, t, n["id"])
            self.warn(
                f"moved variable-length array {n['name']} to a zero-initialized vector", repair=True
            )
            return f"let mut {var}: {t.rust} = vec![{initial}; {count}];"
        self.locals[n["name"]] = (var, t, n["id"])
        if t.tag == "ptr":
            init = children(n)[0] if n.get("init") else None
            if self.types.is_node(t):
                value = nodes.new(self, init, t.item)
                self.pointers[n["id"]] = nodes.pointer(t.item, var)
                return f"let mut {var}: Option<CNodeId> = {value};"
            literal = storage.literal_binding(self, n, init, initialize=True) if init else None
            if literal:
                return literal
            info = storage.allocation(self, init) if init else None
            prefix = ""
            if n["id"] in self.owners:
                store = self.owners[n["id"]]
                self.owned_buffers.add(store)
                element = storage.owned_element(self.types, t.item)
                prefix = f"let mut {store}: Vec<{element}> = Vec::new();\n"
            original = strip(init) if init else {}
            row_place = (
                storage.row_place(self, original)
                if original.get("kind") == "ArraySubscriptExpr"
                else None
            )
            if n["id"] in self.reservations:
                length, capacity = self.reservations[n["id"]]
                self.warn(f"Initialized {n['name']} with ordered writes into a reserved vector.")
                prefix += f"let {capacity} = ({self.val(length)}) as usize; "
                p = Pointer(
                    store, t.item, f"{store}.try_reserve_exact({capacity}).ok().map(|_| 0usize)"
                )
            elif info:
                p = storage.allocate(self, n, info)
            elif row_place:
                captured = storage.captured_row(self, original, var, t.item)
                if captured:
                    self.pointers[n["id"]], initialization = captured
                    return prefix + initialization
                # Borrow the selected allocation once. Keeping an expression
                # like table[i] as a cursor base would reevaluate i on each
                # dereference and could silently follow a replaced row.
                row = self.fresh("row")
                method = "as_ref" if t.item.const else "as_mut"
                borrow = "&" if t.item.const else "&mut "
                self.pointers[n["id"]] = Pointer(row, t.item, var)
                return (
                    prefix + f"let ({row}, mut {var}) = match ({row_place}).{method}() {{ "
                    f"Some(c_data) => ({borrow}c_data[..], Some(0usize)), "
                    f"None => ({borrow}[][..], None) }};"
                )
            elif (
                original.get("kind") == "CompoundLiteralExpr"
                and self.types.of(original).tag == "array"
            ):
                data = self.fresh("literal")
                prefix += f"let mut {data} = {self.val(original)};\n"
                p = Pointer(data, t.item)
            elif (
                original.get("kind") == "ArraySubscriptExpr"
                and self.types.of(original).tag == "array"
            ):
                a, b = children(original)
                table = self.ptr(a)
                table.check_capture()
                row = self.fresh("row")
                idx = (
                    table.shifted(self.val(b)).index
                    if table.position
                    else f"({self.val(b)}) as usize"
                )
                prefix += f"let {row} = {idx};\n"
                p = Pointer(f"{table.base}[{row}]", t.item)
            else:
                p = self.ptr(init) if init else Pointer("", t.item, "None")
                p.check_capture()
            self.pointers[n["id"]] = replace(p, position=var)
            return prefix + f"let mut {var}: Option<usize> = {p.option};"
        if not n.get("init") and not t.numeric:
            if n["id"] in self.initializers:
                _, name = self.initializers[n["id"]]
                self.warn(f"Folded {name} into the complete zero initializer for {n['name']}.")
            else:
                self.warn(f"zero-initialized local storage {n['name']} before use", repair=True)
        value = self.initializer(n, t)
        return f"let mut {var}: {t.rust} = {value};"

    def scoped(self, emit, *args):
        outer, bindings = self.types, self.locals
        self.types = outer.scope()
        self.locals = bindings.copy()
        try:
            return emit(*args)
        finally:
            self.types, self.locals = outer, bindings

    def block(self, n):
        items = children(n) if n["kind"] == "CompoundStmt" else [n]
        return "{\n" + self.scoped(self.sequence, items) + "\n}"

    def sequence(self, items):
        # A forward jump to a later sibling exits a labelled block. Do not
        # manufacture a state machine or silently skip arbitrary initializers.
        for i, n in enumerate(items):
            if n["kind"] == "LabelStmt":
                key = n["declId"]
                label = self.fresh("forward")
                start = next(
                    (
                        j
                        for j, x in enumerate(items[:i])
                        if any(y.get("targetLabelDeclId") == key for y in walk(x))
                    ),
                    i,
                )
                before = self.sequence(items[:start])
                self.labels[key] = label
                middle = self.sequence(items[start:i])
                del self.labels[key]
                rest = self.sequence(children(n) + items[i + 1 :])
                return f"{before}\n'{label}: {{ {middle} }}\n{rest}"
        lines = []
        previous = None
        folded = set()
        for i, n in enumerate(items):
            if n.get("id") in folded:
                previous = None
                continue
            if n.get("kind") == "DeclStmt" and self.types.records and len(children(n)) == 1:
                var = children(n)[0]
                init = initialization.record_initializer(self, var, items[i + 1 :])
                if init:
                    self.initializers[var["id"]] = init
                    folded.add(init[0])
            if n.get("kind") == "DeclStmt" and self.owners:
                fill = initialization.sequential_fill(self, n, items[i + 1 :])
                if fill:
                    owner, store, length = fill
                    capacity = self.fresh("capacity")
                    self.reservations[owner] = length, capacity
                    self.pushes[store] = owner, capacity
            lines.append(storage.move_after_free(self, previous, n) or self.statement(n))
            previous = n
        return "\n".join(lines)

    def statement(self, n):
        if not n:
            return ""
        k = n["kind"]
        args = children(n)
        if k == "CompoundStmt":
            return self.block(n)
        if k == "DeclStmt":
            return "\n".join(self.declaration(x) for x in args)
        if k == "NullStmt":
            return ""
        if k == "ReturnStmt":
            if not args:
                return "return;"
            expr = args[0]
            if self.signature.storage == "node":
                return f"return {nodes.new(self, expr, self.signature.result.item)};"
            if self.signature.storage == "literal":
                return f"return {storage.literal_return(self, expr)};"
            if (
                self.signature.origin is not None
                and expr.get("kind") == "CStyleCastExpr"
                and expr.get("castKind") == "NoOp"
                and self.types.of(expr["inner"][0]).tag == "ptr"
                and self.types.of(expr["inner"][0]).item.plain()
                == self.signature.result.item.plain()
            ):
                # Returning an index grants no write access to a const slice.
                expr = expr["inner"][0]
                self.warn("returned a checked offset instead of casting away const")
            v = self.expr(expr)
            if isinstance(v, Pointer):
                if not v.base and v.carried:
                    fail(n, "return of a loop-carried cursor needs a known allocation")
                origin = self.signature.origin
                storage_name = self.signature.storage
                if storage_name in ("owned", "mixed"):
                    if not v.base:
                        return f"return {{ let _ = {v.option}; None }};"
                    if storage_name == "mixed" and v.base == self.params[origin]:
                        return f"return {v.option}.map(CBufferResult::Borrowed);"
                    if v.base not in self.owned_buffers:
                        fail(n, "returned storage has no unique owner")
                    value = v.base if storage_name == "owned" else f"CBufferResult::Owned({v.base})"
                    return (
                        f"return {v.option}.map(|c_pos| {{ "
                        f'assert!(c_pos == 0, "return of interior allocation"); {value} }});'
                    )
                if v.base and v.base != (storage_name or self.params[origin]):
                    fail(n, "cannot return pointer to unrelated or local storage")
                v = v.option
            return f"return {v};"
        if k == "IfStmt":
            test = self.condition(args[0])
            diagnostic = storage.allocation_diagnostic(self, args[0], args[1])
            if diagnostic:
                self.allocation_errors.add(diagnostic)
            then = self.block(args[1])
            other = " else " + self.block(args[2]) if len(args) > 2 else ""
            return f"if {test} {then}{other}"
        if k in ("ForStmt", "WhileStmt", "DoStmt"):
            return self.scoped(self.loop, k, args)
        if k == "SwitchStmt":
            return self.scoped(self.switch, *args)
        if k == "BreakStmt":
            return self.breaks[-1]
        if k == "ContinueStmt":
            return self.continues[-1]
        if k == "GotoStmt":
            label = self.labels.get(n["targetLabelDeclId"])
            if not label:
                fail(n, "only structured forward jumps are supported")
            return f"break '{label};"
        if k == "AttributedStmt" and all(x["kind"] == "FallThroughAttr" for x in args[:-1]):
            return self.statement(args[-1])
        if k == "BinaryOperator" and n.get("opcode") == "=" and self.types.of(args[0]).tag == "ptr":
            if self.types.is_node(self.types.of(args[0])):
                return nodes.assign(self, *args).option + ";"
            row = None if self.cursor_slot(args[0]) else storage.set_row(self, *args)
            if row:
                return row
            key = ref(args[0]).get("id")
            if key in self.pointers and n["id"] in self.rebindings:
                literal = storage.literal_binding(self, ref(args[0]), args[1], initialize=False)
                if literal:
                    return literal
            if (
                key in self.owners
                and n["id"] in self.rebindings
                and storage.allocation(self, args[1])
            ):
                # A new allocation needs a fresh owner, so a surviving alias
                # keeps referring to the old storage and a free stays final.
                store = self.fresh("buffer")
                self.owners[key] = store
                self.owned_buffers.add(store)
                code = self.expr(n)
                return f"let mut {store}=Vec::new(); {code.option};"
            return self.update(n, args[0], "", args[1], discard=True) + ";"
        if k == "CompoundAssignOperator":
            return self.update(n, args[0], n["opcode"][:-1], args[1], discard=True) + ";"
        if k == "UnaryOperator" and n.get("opcode") in ("++", "--"):
            return self.update(n, args[0], n["opcode"][0], None, discard=True) + ";"
        if k == "CallExpr":
            code = self.call(n, discard=True)
        elif k == "BinaryOperator" and n["opcode"] == ",":
            return self.statement(args[0]) + "\n" + self.statement(args[1])
        elif k == "BinaryOperator" and n["opcode"] == "=" and self.types.of(args[0]).tag != "ptr":
            if n["id"] in self.pushes:
                owner, capacity = self.pushes[n["id"]]
                p = self.pointers[owner]
                return (
                    f"{{ let c_element = {self.val(args[1])}; "
                    f"assert!({p.option} == Some(0) && {p.base}.len() < {capacity}, "
                    f'"invalid C allocation"); {p.base}.push(c_element); }}'
                )
            lhs, rhs = self.val(args[0]), self.val(args[1])
            if "[" in lhs and ("[" in rhs or "(" in rhs):
                return f"{{ let c_value = {rhs}; {lhs} = c_value; }}"
            return f"{lhs} = {rhs};"
        else:
            code = self.expr(n)
        if isinstance(code, Pointer):
            code = code.option
        return code + ";"

    def loop(self, k, args):
        storage.seed_loop_cursors(self, args)
        head = tail = ""
        cond = "true"
        if k == "ForStmt":
            init, _, test, step, body = args
            head = self.statement(init)
            cond = self.condition(test) if test else "true"
            tail = self.statement(step)
        elif k == "WhileStmt":
            test, body = args
            cond = self.condition(test)
        else:
            body, test = args
            tail = f"if !{self.condition(test)} {{ break; }}"
        label = (
            self.fresh("step")
            if tail and any(x.get("kind") == "ContinueStmt" for x in walk(body))
            else ""
        )
        outer = self.fresh("loop")
        self.breaks.append(f"break '{outer};")
        self.continues.append(f"break '{label};" if label else f"continue '{outer};")
        code = self.block(body)
        self.breaks.pop()
        self.continues.pop()
        if label:
            code = f"'{label}: {code}"
        loop = "loop" if cond == "true" else f"while {cond}"
        return f"{{ {head}\n'{outer}: {loop} {{\n{code}\n{tail}\n}} }}"

    def switch(self, test, body):
        # Select a start position once, then execute all later arms until break.
        # The labelled block does not intercept a surrounding loop's continue.
        items = children(body) if body["kind"] == "CompoundStmt" else [body]
        groups = []
        cases = []
        default = None
        for node in items:
            if node["kind"] in ("CaseStmt", "DefaultStmt"):
                groups.append([])
            while node["kind"] in ("CaseStmt", "DefaultStmt"):
                if node["kind"] == "CaseStmt":
                    if len(children(node)) != 2:
                        fail(node, "case ranges need review")
                    value = node["inner"][0]
                    cases.append(
                        (
                            cast(self.val(value), self.types.of(value), self.types.of(test)),
                            len(groups) - 1,
                        )
                    )
                else:
                    default = len(groups) - 1
                node = node["inner"][-1]
            if not groups:
                fail(node, "statement before first switch label")
            groups[-1].append(node)
        if default is None:
            default = len(groups)
        label = self.fresh("switch")
        self.breaks.append(f"break '{label};")
        # Use a direct match for literal labels without fallthrough. A C
        # break nested in a condition still exits the whole labelled block.
        final = {"ReturnStmt", "ContinueStmt", "GotoStmt", "BreakStmt"}
        simple = all(arm[-1]["kind"] in final for arm in groups[:-1])
        if simple and all(re.fullmatch(r"\d+[iu]\d+", v) for v, _ in cases):
            code = [f"'{label}: {{ match {self.val(test)} {{"]
            for i, arm in enumerate(groups):
                if i == default:
                    continue
                keys = " | ".join(v for v, group in cases if group == i)
                statements = arm[:-1] if arm[-1]["kind"] == "BreakStmt" else arm
                code.append(f"{keys} => {{ {self.sequence(statements)} }},")
            tail = self.sequence(groups[default]) if default < len(groups) else ""
            code.append(f"_ => {{ {tail} }}")
            self.breaks.pop()
            return "\n".join(code) + "\n} }"
        code = [f"'{label}: {{ let c_key = {self.val(test)};"]
        choices = "".join(f"if c_key == {v} {{ {i}usize }} else " for v, i in cases)
        code.append(f"let c_case = {choices}{{ {default}usize }};")
        for i, items in enumerate(groups):
            code.append(f"if c_case <= {i}usize {{ {self.sequence(items)} }}")
        self.breaks.pop()
        return "\n".join(code) + "\n}"
