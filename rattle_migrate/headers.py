"""Conservative recovery for C snippets that expect standard declarations."""

import re
from pathlib import Path

from .c import Rejected

# Only these names are eligible, even if the compiler mentions other headers
# in diagnostics. Resolve headers from the toolchain, never via the project.
DECLARATIONS = {
    "stdbool": "bool true false",
    "stddef": "NULL size_t ptrdiff_t",
    "limits": "INT_MIN INT_MAX UINT_MAX LONG_MIN LONG_MAX ULONG_MAX LLONG_MIN LLONG_MAX ULLONG_MAX CHAR_MIN CHAR_MAX CHAR_BIT",
    "stdint": "uint8_t int8_t uint16_t int16_t uint32_t int32_t uint64_t int64_t SIZE_MAX",
    "stdio": "stdin stdout stderr EOF printf fprintf snprintf sprintf getchar putchar fgets puts fputc fputs scanf perror",
    "stdlib": "malloc realloc calloc free atoi atol atoll exit abort rand srand abs labs llabs qsort",
    "string": "strlen strchr strrchr strstr strncmp strcmp memcpy memmove memcmp memchr memset strcpy strncpy strcat",
    "math": "floor floorf ceil ceilf round roundf pow powf sqrt sqrtf fabs fabsf fmod fmodf log log2 log10 exp sin cos tan",
    "ctype": "isdigit isalpha isspace isalnum isupper islower toupper tolower isxdigit ispunct",
    "assert": "assert",
    "sys/types": "uint ushort ulong",
}

NAMES = {symbol: key for key, names in DECLARATIONS.items() for symbol in names.split()}
UNKNOWN = re.compile(
    r": error: (?:use of undeclared identifier|unknown type name|call to undeclared (?:library )?function) '([a-zA-Z0-9_]+)'"
)


def missing(errors):
    names = set()
    for error in errors:
        match = UNKNOWN.search(error)
        if not match:
            continue
        symbol = match[1]
        if symbol in NAMES:
            names.add(NAMES[symbol])
        elif re.fullmatch("U?INT(?:8|16|32|64)_(?:MIN|MAX|C)", symbol):
            names.add("stdint")
    return names


def prototypes(errors, nodes, source):
    """Recover simple forward calls from actual definitions in this file.

    The partial AST after an undeclared call still includes later definitions.
    Build a declaration from the resolved signature, then let Clang check
    the entire file again. Never copy a body, directive or arbitrary spelling.
    """
    names = {
        m[1]
        for error in errors
        if (
            m := re.search(
                r": error: call to undeclared function '([A-Za-z_]\w*)'", error, re.ASCII
            )
        )
    }
    declarations = {}
    scalar = r"(?:unsigned |signed )?(?:char|short|int|long|long long)"
    arg = rf"(?:const )?{scalar}(?: \*)?"
    pattern = rf"int \((void|{arg}(?:, {arg})*)\)"
    for node in nodes:
        name = node.get("name")
        if (
            name in names
            and node.get("kind") == "FunctionDecl"
            and node.get("source") == source
            and node.get("storageClass") != "static"
            and any(x.get("kind") == "CompoundStmt" for x in node.get("inner", ()))
        ):
            match = re.fullmatch(pattern, node["type"]["qualType"])
            if match:
                declarations[name] = f"int {name}({match[1]});"
    return declarations


def preamble(names, flags):
    """Use the toolchain search order so #include_next starts in the right place."""
    dirs = [Path(value) for flag, value in zip(flags, flags[1:]) if flag in ("-I", "-isystem")]
    lines = []
    for name in sorted(names):
        if any((d / (name + ".h")).is_file() for d in dirs):
            raise Rejected(
                f"project header shadows <{name}.h>, supply the intended include explicitly"
            )
        lines.append(f"#include <{name}.h>")
    return lines


def documented_record(text, errors):
    """Recognize one complete, self-linked struct in a leading API contract.

    Only identifiers enter the reconstructed declaration. No directives,
    expressions, pragmas, or fragments of unrelated comments are accepted.
    """
    first, end, _ = text.lstrip().partition("*/")
    if not end or not first.startswith("/*"):
        return None
    lines = [line.strip().removeprefix("*").strip() for line in first[2:].splitlines()]
    lines = [line for line in lines if line]
    if len(lines) < 5 or not lines[0].startswith("Definition for ") or lines[-1] != "};":
        return None
    match = re.fullmatch(r"struct ([A-Za-z_]\w*)\s*\{", lines[1], re.ASCII)
    if not match:
        return None
    tag = match[1]
    if not any("incomplete" in e and f"'struct {tag}'" in e for e in errors):
        return None
    members = []
    linked = False
    for line in lines[2:-1]:
        match = re.fullmatch(rf"(int\s+|struct {tag}\s*\*\s*)([A-Za-z_]\w*)\s*;", line, re.ASCII)
        if not match:
            return None
        link = match[1].startswith("struct")
        linked |= link
        members.append((f"struct {tag} *" if link else "int ") + match[2] + ";")
    if linked:
        return f"struct {tag} {{ {' '.join(members)} }};"
    return None
