"""Inspect a checked lower-bound checkpoint or replay it with local inputs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parent
PRG = "5374abb64cfb9b5d961856c60166cedc55859164cf2b8867730e144fa2bdd594"
VIA = "0770&FF=01,0772&FF=02,075F&FF=00,075C&FF=00"
GOALS = "075F&FF=07,0770&FF=02"
CASES = ("claim", "more", "fact")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


EXPECT = [
    "--expect-before", "17827", "--expect-shifts", "any",
    "--expect-clock", "from-start", "--expect-flags", "3",
    "--expect-dmc-silent", "1", "--expect-prg-len", "32768",
    "--expect-goals", GOALS, "--expect-prg-sha256", PRG,
]


def value(args, flag):
    """The one value of a flag that must occur exactly once."""
    require(args.count(flag) == 1, f"{flag} must occur once")
    return args[args.index(flag) + 1]


def chain_arguments(record, case):
    """A chain of gated books (version 2) lists its arguments in the record.
    What is claimed is checked here and not taken from the record."""
    args = list(record["checks"][case]["args"])
    require(all(type(arg) is str and "/" not in arg for arg in args), "bad argument")
    require(args[-len(EXPECT):] == EXPECT, "the claim is about another game or goal")
    require(value(args, "--via") == VIA and value(args, "--via-delay") == "152",
            "the claim uses another first part")
    require(value(args, "--remaining") == str(record["lower"] - 152 + int(case == "more")),
            "the claim asks for another number of frames")
    return args


def arguments(record, case):
    """Exact arguments after the image. The higher claim replaces four inputs."""
    require(case in CASES, "unknown case")
    if record["version"] == 2:
        return chain_arguments(record, case)
    suffix = "-more" if case == "more" else ""
    book = "-fact" if case == "fact" else suffix
    remaining = record["lower"] - 152 + int(case == "more")
    args = [
        "p152-meta.rlft", "--blocks", "p152-pages.rblk",
        "--threads", str(record["threads"]), "--jobs", "1",
        "--via", VIA, "--via-delay", "152",
        "--segment", f"book{book}.rlft", "--remaining", str(remaining),
        "--also", f"pending{suffix}.rlft",
        "--also", f"reload{suffix}.rlft", "--also-joint", "reload.rltj",
        "--also", f"over{suffix}.rlft", "--also-joint", "over.rltj",
        "--hand", "0", "1", "1", "3", "--hand", "0", "1", "1", "5",
        "--hand", "2", "1", "1", "6", "--hand", "3", "1", "1", "7",
        "--hand", "3", "1", "1", "6",
        "--gates", "0", "chain.rlg", "--gate-joint", "wait.rltj",
        "--gates", "1", "pending.rlg",
    ]
    for name in record["joint_order"]:
        args.extend(["--gate-joint", name])
    return args + EXPECT


def cores():
    """The cores this process may use, at most 14. The published times and memory are for 14 threads."""
    if hasattr(os, "sched_getaffinity"):
        return min(len(os.sched_getaffinity(0)), 14)
    return min(os.cpu_count() or 1, 14)


def run_arguments(record, case, threads):
    """The arguments of a run. The number of threads changes its time and its memory, but not what
    is claimed, so a record of version 2 leaves it open."""
    args = arguments(record, case)
    if record["version"] == 2:
        require("--threads" not in args and args[3].startswith("--"), "no place for the threads")
        args[3:3] = ["--threads", str(threads)]
    return args


def manifest(record):
    return "".join(f"{sha}  {name}\n" for name, _, sha in record["files"]).encode("ascii")


def verdict(lower, case, tables=4, exits=5, gates="chain.rlg", book=None):
    """The exact line of the checker. `book` is the first book of a chain (version 2)."""
    if case == "claim":
        return (f"segment lower={lower} before=17827 clock=from-start flags=0x0003 "
                f"goals={GOALS} checkpoint={VIA} entry_l_min=152 remaining={lower - 152} "
                f"prg_len=32768 prg_sha256={PRG} initial_shifts=any tables={tables} exits={exits}")
    if case == "more":
        return f"rejected: gate=0 row=0: the price does not leave enough of the claim [{gates}]"
    if book is None:
        return f"rejected: gate=0 row=0: a member of the certificate and a row do not fit [{gates}]"
    return ("rejected: gate=0 row=0 byte=$075F: the set in the next table lacks a value of a byte "
            f"[{book}]")


def load(lower, *, compact=False):
    base = HERE / "compact" if compact else HERE
    record = json.loads((base / f"{lower}.json").read_text(encoding="utf-8"))
    require(record["version"] in (1, 2) and record["lower"] == lower, "wrong checkpoint")
    for key in ("manifest_sha256", "checker_sha256", "receipt_manifest_sha256"):
        require(re.fullmatch("[0-9a-f]{64}", record[key]), f"invalid {key}")
    shape = (4, 5)
    if record["version"] == 1:
        require(type(record["threads"]) is int and record["threads"] > 0, "bad thread count")
        order = record["joint_order"]
        expected = {"book.rltj"} | {f"part{i}.rltj" for i in range(1, len(order))}
        require(len(order) == len(expected) and set(order) == expected, "joint books differ")
    else:
        shape = (record["tables"], record["exits"])
        require(all(type(n) is int and n >= 0 for n in shape), "bad counts of tables or exits")
    require(hashlib.sha256(manifest(record)).hexdigest() == record["manifest_sha256"],
            "input manifest mismatch")
    names = set()
    for name, size, sha in record["files"]:
        require(name not in names and type(size) is int and size > 0, f"bad record for {name}")
        require(re.fullmatch("[0-9a-f]{64}", sha), f"invalid digest for {name}")
        names.add(name)
    used = set()
    for case in CASES:
        args = arguments(record, case)
        gates = args[args.index("--gates") + 2]
        book = args[args.index("--gate-joint") + 1] if record["version"] == 2 else None
        require(record["checks"][case]["result"] == verdict(lower, case, *shape, gates, book),
                f"{case} result differs")
        used.update(arg for arg in args if "." in arg)
        digest = hashlib.sha256("\0".join(args).encode("ascii")).hexdigest()
        require(digest == record["checks"][case]["args_sha256"], f"{case} arguments differ")
    require(used == names, "listed inputs differ from the three command lines")
    return record


def check_files(record, packet):
    for name, size, sha in record["files"]:
        path = packet / name
        require(path.stat().st_size == size, f"size mismatch for {name}")
        require(sha256(path) == sha, f"digest mismatch for {name}")


def replay(record, packet, checker, image, threads=1):
    require(sha256(checker) == record["checker_sha256"], "checker digest mismatch")
    for case in CASES:
        print(f"Checking {case}", flush=True)
        cmd = [str(checker), str(image)] + run_arguments(record, case, threads)
        run = subprocess.run(cmd, cwd=packet, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        result = record["checks"][case]
        code = 0 if case == "claim" else 1
        line = (result["result"] + "\n").encode("ascii")
        if run.returncode != code or run.stdout != line:
            raise ValueError(f"{case} returned {run.returncode}, output={run.stdout!r}")
        print(result["result"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lower", type=int, help="checked frame count")
    parser.add_argument("--compact", action="store_true",
                        help="use the separately checked compact packet for this bound")
    parser.add_argument("--manifest", action="store_true", help="write PACKET.sha256 to stdout")
    parser.add_argument("--from-lower", type=int, help="compare inputs to an original checkpoint")
    parser.add_argument("--packet", type=Path, help="verify the contents of this input directory")
    parser.add_argument("--checker", type=Path, help="run this exact liftcheck binary")
    parser.add_argument("--image", type=Path, help="local iNES image for the replay")
    parser.add_argument("--threads", type=int, default=cores(),
                        help="threads for the checks from 769 on (default: all cores, at most 14)")
    opt = parser.parse_args()
    if opt.manifest and (opt.packet or opt.from_lower is not None or opt.checker or opt.image):
        parser.error("--manifest is a separate export")
    if opt.checker or opt.image:
        if not (opt.checker and opt.image and opt.packet):
            parser.error("replay needs --packet, --checker and --image together")
    if opt.threads < 1:
        parser.error("--threads needs a number above 0")
    record = load(opt.lower, compact=opt.compact)
    if opt.manifest:
        sys.stdout.buffer.write(manifest(record))
        return
    files = record["files"]
    variant = " (compact)" if opt.compact else ""
    print(f"{opt.lower} frames{variant}, {len(files)} inputs, {sum(x[1] for x in files):,} bytes")
    if opt.from_lower is not None:
        old = {row[2] for row in load(opt.from_lower)["files"]}
        need = [size for _, size, sha in files if sha not in old]
        print(f"Absent from {opt.from_lower} by digest: {len(need)} inputs, {sum(need):,} bytes")
    if opt.packet:
        check_files(record, opt.packet)
        print("All input sizes and hashes match")
    if opt.checker:
        replay(record, opt.packet, opt.checker.resolve(), opt.image.resolve(strict=True),
               opt.threads)
        print("Claim and both controls matched")
    else:
        print("Checker not run")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"checkpoint error: {exc}")
