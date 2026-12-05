"""Reading snapshot files: plain JSON or gzip-compressed JSON (.json.gz).

The format is told by the gzip magic bytes, not the file name, the same way
the C++ solver does it (solver/src/snapshot.cpp). Every Python loader of a
snapshot goes through load().

    python -m fetcher.snapshot_file compress data/snapshot_<block>.json [--out F]

writes data/snapshot_<block>.json.gz (deterministic: no file name or time in
the gzip header, so the same JSON always gives the same bytes) and checks
that it decompresses to the original.
"""

import argparse
import gzip
import json
import sys
from pathlib import Path

GZIP_MAGIC = b"\x1f\x8b"


def is_snapshot_name(path: Path) -> bool:
    """snapshot_<block>.json or snapshot_<block>.json.gz (not .meta.json)."""
    name = path.name
    return name.startswith("snapshot_") and (name.endswith(".json") or name.endswith(".json.gz")) \
        and not name.endswith(".meta.json")


def snapshot_paths(folder: Path) -> list[Path]:
    """Every snapshot file in a folder, plain or compressed, sorted by name."""
    paths = []
    for path in sorted(folder.iterdir()):
        if path.is_file() and is_snapshot_name(path):
            paths.append(path)
    return paths


def block_of(path: Path) -> int:
    """The block number in snapshot_<block>.json[.gz]."""
    return int(path.name.split(".")[0].split("_")[1])


def meta_path(path: Path) -> Path:
    """snapshot_<block>.meta.json beside snapshot_<block>.json[.gz]."""
    return path.with_name(path.name.split(".")[0] + ".meta.json")


def read_bytes(path: Path) -> bytes:
    data = Path(path).read_bytes()
    if data[:2] == GZIP_MAGIC:
        return gzip.decompress(data)
    return data


def load(path: Path) -> dict:
    return json.loads(read_bytes(path).decode("utf-8"))


def compress(path: Path, out: Path | None = None) -> Path:
    if out is None:
        out = path.with_name(path.name + ".gz")
    original = path.read_bytes()
    packed = gzip.compress(original, compresslevel=9, mtime=0)
    out.write_bytes(packed)
    if gzip.decompress(out.read_bytes()) != original:
        raise RuntimeError(f"{out} does not decompress to {path}")
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Compress a snapshot to .json.gz.")
    parser.add_argument("command", choices=["compress"])
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--out", type=Path, help="default: the snapshot's path + .gz")
    args = parser.parse_args(argv)
    out = compress(args.snapshot, args.out)
    print(f"wrote {out}: {out.stat().st_size:,} bytes ({args.snapshot.stat().st_size:,} uncompressed)")


if __name__ == "__main__":
    main(sys.argv[1:])
