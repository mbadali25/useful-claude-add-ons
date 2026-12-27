#!/usr/bin/env python3
"""report.py <first build> <second build>: size, SHA-256 and whether the two builds are identical (CI)."""
import hashlib
import os
import sys


def main(first_path, second_path):
    with open(first_path, "rb") as handle:
        first = handle.read()
    with open(second_path, "rb") as handle:
        second = handle.read()
    same = "identical" if first == second else "DIFFERENT"
    line = (f"{os.environ.get('TARGET', 'local')}: {len(first)} bytes, sha256 {hashlib.sha256(first).hexdigest()}, "
            f"second build {same} (same runner, same source path)")
    print(f"::notice::{line}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
