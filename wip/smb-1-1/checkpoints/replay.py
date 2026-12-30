"""Inspect a checked lower-bound checkpoint or replay it with local inputs."""

import argparse
import hashlib
import json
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


def arguments(record, case):
    """Exact arguments after the image. The higher claim replaces four inputs."""
    require(case in CASES, "unknown case")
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
    return args + [
        "--expect-before", "17827", "--expect-shifts", "any",
        "--expect-clock", "from-start", "--expect-flags", "3",
        "--expect-dmc-silent", "1", "--expect-prg-len", "32768",
        "--expect-goals", GOALS, "--expect-prg-sha256", PRG,
    ]


def manifest(record):
    return "".join(f"{sha}  {name}\n" for name, _, sha in record["files"]).encode("ascii")


def verdict(lower, case):
    if case == "claim":
        return (f"segment lower={lower} before=17827 clock=from-start flags=0x0003 "
                f"goals={GOALS} checkpoint={VIA} entry_l_min=152 remaining={lower - 152} "
                f"prg_len=32768 prg_sha256={PRG} initial_shifts=any tables=4 exits=5")
    if case == "more":
        reason = "the price does not leave enough of the claim"
    else:
        reason = "a member of the certificate and a row do not fit"
    return f"rejected: gate=0 row=0: {reason} [chain.rlg]"


def load(lower, *, compact=False):
    base = HERE / "compact" if compact else HERE
    record = json.loads((base / f"{lower}.json").read_text(encoding="utf-8"))
    require(record["version"] == 1 and record["lower"] == lower, "wrong checkpoint")
    require(type(record["threads"]) is int and record["threads"] > 0, "bad thread count")
    for key in ("manifest_sha256", "checker_sha256", "receipt_manifest_sha256"):
        require(re.fullmatch("[0-9a-f]{64}", record[key]), f"invalid {key}")
    order = record["joint_order"]
    expected = {"book.rltj"} | {f"part{i}.rltj" for i in range(1, len(order))}
    require(len(order) == len(expected) and set(order) == expected, "joint books differ")
    require(hashlib.sha256(manifest(record)).hexdigest() == record["manifest_sha256"],
            "input manifest mismatch")
    names = set()
    for name, size, sha in record["files"]:
        require(name not in names and type(size) is int and size > 0, f"bad record for {name}")
        require(re.fullmatch("[0-9a-f]{64}", sha), f"invalid digest for {name}")
        names.add(name)
    used = set()
    for case in CASES:
        require(record["checks"][case]["result"] == verdict(lower, case), f"{case} result differs")
        args = arguments(record, case)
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


def replay(record, packet, checker, image):
    require(sha256(checker) == record["checker_sha256"], "checker digest mismatch")
    for case in CASES:
        print(f"Checking {case}", flush=True)
        cmd = [str(checker), str(image)] + arguments(record, case)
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
    opt = parser.parse_args()
    if opt.manifest and (opt.packet or opt.from_lower is not None or opt.checker or opt.image):
        parser.error("--manifest is a separate export")
    if opt.checker or opt.image:
        if not (opt.checker and opt.image and opt.packet):
            parser.error("replay needs --packet, --checker and --image together")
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
        replay(record, opt.packet, opt.checker.resolve(), opt.image.resolve(strict=True))
        print("Claim and both controls matched")
    else:
        print("Checker not run")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"checkpoint error: {exc}")
