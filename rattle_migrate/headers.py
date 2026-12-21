"""Conservative recovery for C snippets that expect standard declarations."""

import re
from pathlib import Path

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


def flags(names, resource):
    result = []
    for name in sorted(names):
        folder = (
            resource / "include"
            if name in ("stddef", "stdbool", "limits")
            else Path("/usr/include")
        )
        result.extend(["-include", str(folder / (name + ".h"))])
    return result
