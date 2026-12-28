#!/usr/bin/env python3
"""Append one row to a decision log (TSV). Never rewrites earlier rows.

decision-log.py FILE PHASE DECISION WHY EVIDENCE RESULT
"""
import os
import re
import sys
from datetime import datetime, timezone

HEADER = "ts\tphase\tdecision\twhy\tevidence\tresult\n"


def cell(value):
    value = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", value).strip()
    # A spreadsheet reads =+-@ as a formula; a leading double quote opens a quoted
    # field, which hides a formula and can swallow the following rows.
    return "'" + value if value[:1] in ("=", "+", "-", "@", '"') else value


def main(argv):
    if len(argv) != 6 or not all(a.strip() for a in argv):
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 1
    path, cells = argv[0], argv[1:]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    last = b""
    if os.path.exists(path) and os.path.getsize(path):
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            last = f.read(1)
    with open(path, "a", encoding="utf-8", newline="") as f:
        if not last:
            f.write(HEADER)
        elif last != b"\n":  # edited by hand or merged: do not glue rows together
            f.write("\n")
        f.write("\t".join([ts] + [cell(c) for c in cells]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
