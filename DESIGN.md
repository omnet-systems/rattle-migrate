# How C translation works

A migration produces source for Rattle's [Rust dialect](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md). The supported data model is x86-64 Linux with signed `char`, 32-bit `int`, 64-bit `long` and 64-bit pointers. Generated interfaces can differ from the C ABI.

## From source to report

1. [The CLI](rattle_migrate/cli.py) inventories regular C files and headers. Independent mode isolates each file. Project mode collects definitions across translation units and preserves file-local linkage. Repeated `--function` arguments select an entry point set and its dependencies.
2. [The compact frontend](rattle_migrate/c.py) handles simple independent files with pycparser and a small fixed-width type prelude. Automatic mode can retry with Clang. Project, preprocessor, selection and nondefault standard options use [typed Clang syntax trees](rattle_migrate/clang.py). The [compilation database reader](rattle_migrate/compilation.py) accepts selected flags as data and never executes recorded commands.
3. [Program analysis](rattle_migrate/program.py) resolves signatures, global state, callback arguments and nullability before [lowering bodies](rattle_migrate/lower.py). A file that needs an unsupported representation stays in review. Unresolved calls never turn into stubs.
4. The CLI uses rustfmt when available for Clang output and runs rustc metadata, type and borrow checks with unsafe code forbidden. Only successful bodies get a dialect marker and a generated crate. An optional [Bazel workspace](rattle_migrate/bazel.py) supplies one target per emitted crate. The source tree stays intact.

## Ownership and bounds

| C construct | Generated contract |
| --- | --- |
| Pointer to contiguous storage | Bounded slice. The caller supplies the accessible extent. Independent writable borrows must be disjoint. |
| Nullable or moving cursor | An optional element position within one backing store. A shifted cursor retains access to its prefix. Null and an empty non-null slice are different. |
| Aliased call arguments | Where the common root is known, a specialized helper takes one backing slice and separate positions. Supported `T **` cursor arguments update the position by reference. |
| Borrowed return | An optional offset into a particular input identified in the warnings. A literal result uses an optional static read-only slice. |
| Owned return | An optional vector. A direct mix of one known input and fresh allocations uses `Option<CBufferResult<T>>`. Match `Borrowed(offset)` or `Owned(data)` at the boundary. Ambiguous internal consumers stay in review. |
| Pointer table | Optional owned numeric rows. Binding a row captures the selection once. Recursive calls may retain its index only when every use preserves row identity. Output slots require an ownership model. |
| Terminal `free(parameter)` | A qualifying destructor takes an optional vector by value. Passing a borrowed array or using moved storage fails the checks. |
| Linked records | A per-instance `CState` owns indexed pools. An ID contains a slot and generation. Released slots cannot silently revive old IDs. Keep IDs with the original state and record type. |

A loop can use a cursor before the assignment that updates it for the next iteration. The translator retains the position across iterations and checks the storage root. If a nullable call needs a root that cannot be established, it requires review. Equality across separate numeric slices requires live addressed elements. Separate one-past cursors are outside that contract.

The translator checks indexing, null dereferences and signed arithmetic. Small integers promote before arithmetic, unsigned operations wrap at the promoted width and assignment performs narrowing. Shifts have explicit range checks. Operations that would rely on undefined C behavior can stop a generated program. Floating-point results, diagnostics, I/O and allocation failure still need application-specific testing.

## Initialization and repairs

The [initialization pass](rattle_migrate/initialization.py) recognizes counted full writes to fresh numeric allocations. It reserves a vector and pushes the values in order. It also recognizes a local record whose first use calls a complete zero initializer, including constant-bound array loops. It folds the call only when all fields are covered and the body has no other effects. Unknown writes, skipped elements and ambiguous aliases keep the conservative path.

Default mode lists repairs per unit. These can include zero initialization, bounded string operations, a typed adapter for an incompatible comparator cast, or a declaration inferred from evidence in the source. The strict mode `--mode error` refuses repairs and enabled Clang warnings. Informational warnings describe changed interfaces even on successful strict translations.

[Declaration recovery](rattle_migrate/headers.py) uses a fixed list of standard headers or a simple compatible definition later in the same file. Standalone GNU snippets can use a Clang-diagnosed legacy integer declaration. For a missing self-linked record, standalone lazy mode can reconstruct one complete definition from a leading `Definition for …` contract with integer and self-pointer fields. The parser builds declarations from validated identifiers and type names, then asks Clang to check the whole file again. It never uses arbitrary comment text as C. Project mode and an explicit host header disable comment recovery. Prefer the application's real header when available.

Review the original declarations and all reported repairs. A repair can change behavior, especially for invalid inputs or code that relies on object layout, uninitialized memory, allocation failure or a particular library implementation.

## What each check establishes

- A successful compatibility check establishes that rustc accepts the generated body under the recorded configuration.
- A successful `--verify` builds the emitted targets under the pinned Rattle rules. Its guarantees depend on [Rattle's assumptions](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/THREAT_MODEL.md). It never runs the generated program.
- [Differential tests](README.md#examples) execute reviewed inputs, comparing outputs and selected state against C. Each comparison covers only its defined input domain.
- [Corpus results](benchmarks/README.md) give translation counts, repairs, diagnostics and native build results for the exact checked inventories. They do not establish equivalence to C.

Arbitrary casts, unions, bitfields, persistent borrowed pointers, opaque foreign calls, concurrency and device semantics generally need a manual design. Keep manual ports separate from generated directories. The [porting guide](skills/rattle-port/SKILL.md) describes how to check the caller's contract.
