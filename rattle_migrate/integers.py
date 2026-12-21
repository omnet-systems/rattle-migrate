"""Integer operations shared by the two C parsers."""


def checked_shift(op, left, right, tag):
    count = f'u32::try_from({right}).expect("invalid shift")'
    if op == "<<" and tag.startswith("i"):
        # checked_shl checks only the count. C also excludes negative signed
        # inputs and results that the destination cannot represent.
        return (
            f"{{ let c_shifted = {left}; let c_bits = {count}; "
            f'let c_max = {tag}::MAX.checked_shr(c_bits).expect("invalid shift"); '
            'assert!(c_shifted >= 0 && c_shifted <= c_max, "invalid signed C shift"); '
            "c_shifted << c_bits }"
        )
    method = "shl" if op == "<<" else "shr"
    return f'({left}).checked_{method}({count}).expect("invalid shift")'
