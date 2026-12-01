#!/usr/bin/env python3
import os
import sys

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")

from signatures import build

RAW = os.path.join(BASE, "full-raw.json")
OUT = os.path.join(BASE, "signatures.json")


def main():
    if not os.path.exists(RAW):
        print(f"erro: {RAW} ausente; rode o export primeiro")
        return 1
    count = build(RAW, OUT)
    print(f"assinaturas: {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
