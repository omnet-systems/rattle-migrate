# Rattle Migrate

To migrate C, follow [the porting skill](skills/rattle-port/SKILL.md). Keep generated crates separate from manual edits and the original C.

For changes to the translator, use Python 3.10+ and install the checkout in a virtual environment with `python -m pip install -e '.[clang]'`. Run `scripts/check`. With a bootstrapped Rattle toolchain and Bazel, run `scripts/check native` too. Add both a differential example and a rejection or bounds test for new behavior. Preserve the distinction between rustc compatibility, native Rattle execution and verification. Only run trusted, reviewed fixtures.
