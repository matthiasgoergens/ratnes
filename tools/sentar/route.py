"""Search a standalone SMB route and verify an RNM without a reference movie."""
from __future__ import annotations

import argparse
from copy import copy
import json
from pathlib import Path
import subprocess
import tempfile

from tools.video.pipe_client import default_ratnes_cmd
from .capture import Capture, decode
from .cli import check_recording, source_options
from .replay import ROOT
from .smb_export import bundle, check as check_replay, dump
from .smb_opening import compare_capture, opening
from .smb_route import check
from .smb_worker import identity, run


def options(argv):
    parser = argparse.ArgumentParser(prog="sentar route", description=__doc__)
    parser.add_argument("rom", help="standalone cartridge path, inside the sandbox with --builder")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--video", help="1-1 opening at the first 400, or a run with --auto or --guide")
    source.add_argument("--plan", type=Path, help="longer route with measured poses and time windows")
    parser.add_argument("--guide", type=Path, help="visual annotations for --video (requires Node)")
    parser.add_argument("--auto", action="store_true",
                        help="infer the SMB two-warp route from a complete attempt clip (requires Node)")
    parser.add_argument("--paired", action="store_true",
                        help="use two display rows per picture for regular 30 fps SMB video (--auto, NumPy)")
    parser.add_argument("--refine-positions", action="store_true",
                        help="revisit SMB steering and A timing on a fixed grid (--auto, NumPy)")
    parser.add_argument("--find-attempt", action="store_true",
                        help="look for the first 1-1 and the 8-4 finish in a fixed-camera upload")
    parser.add_argument("--locate-screen", action="store_true",
                        help="fit a fixed camera on the first 400 in 1-1 (requires Node)")
    parser.add_argument("--measure-only", action="store_true", help="save measurements without searching")
    source_options(parser.add_argument_group("recording"), "--")
    parser.add_argument("--width", type=int, default=64, help="automatic opening beam width")
    parser.add_argument("--boot", type=int, default=26, help="neutral ticks before Start in opening mode")
    parser.add_argument("--ratnes", help="Ratnes executable")
    parser.add_argument("--builder", action="store_true", help="search on the project builder")
    parser.add_argument("--states", action="store_true", help="save every full machine state")
    parser.add_argument("--pictures", action="store_true", help="export Ratnes screens and palette")
    parser.add_argument("--probe", type=int, default=0, metavar="ROWS",
                        help="check single-bit alternatives on the full console, typically 2")
    parser.add_argument("--lift-probe", type=int, default=0, metavar="TICKS",
                        help="test all 144 non-opposing P1 choices in the lift, typically 6")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("-o", "--output", type=Path, required=True, help="new directory for results")
    parser.set_defaults(shift=0, send_rom=False, progress=1, ignore=[])
    return validate_options(parser, parser.parse_args(argv))


def validate_options(parser, opts):
    if opts.output.exists() or opts.output.is_symlink():
        parser.error("choose a new output directory")
    if not 0 <= opts.probe <= 60 or not 0 <= opts.lift_probe <= 60:
        parser.error("each substitution window must be between 0 and 60")
    if opts.guide and (opts.plan or opts.boot != 26 or opts.width != 64):
        parser.error("use --guide with --video and set boot and width in the guide")
    if opts.auto:
        if opts.guide or opts.plan or opts.boot != 26 or opts.width != 64:
            parser.error("--auto requires --video and cannot take --plan, --guide or opening settings")
        if not (opts.raw or opts.crop or opts.corners or opts.overscan or opts.scale_filter != "area"):
            opts.locate_screen = True
    if opts.paired and not opts.auto:
        parser.error("--paired requires --auto")
    if opts.refine_positions and (not opts.auto or opts.measure_only):
        parser.error("--refine-positions requires --auto with a replay")
    if opts.find_attempt and (not opts.auto or opts.frames or opts.skip or not opts.locate_screen
                              or opts.fps is not None):
        parser.error("--find-attempt requires --auto with a full video, automatic screen and timestamps")
    if opts.locate_screen and (not opts.video or opts.raw or opts.crop or opts.corners
                               or opts.overscan or opts.scale_filter != "area"):
        parser.error("--locate-screen requires a video without a crop, corners, overscan or filter")
    if opts.measure_only and (not (opts.auto or opts.guide or opts.locate_screen)
                              or opts.states or opts.pictures or opts.probe or opts.lift_probe):
        parser.error("--measure-only requires --auto, --guide or --locate-screen and no replay options")
    if opts.video:
        check_recording(parser, opts)
        if not opts.frames and not (opts.guide or opts.auto):
            parser.error("choose the number of opening pictures with --frames")
        if opts.raw and opts.fps is None:
            opts.fps = 0
    elif (opts.skip or opts.frames or opts.fps is not None or opts.raw or opts.crop or opts.corners
          or opts.overscan or opts.scale_filter != "area" or opts.boot != 26 or opts.width != 64):
        parser.error("use clip and opening options with --video only")
    return opts


def polish(opts, folder, args, plan, metadata, result, alignment, rows):
    """Measure once on the verified baseline. Rerun every stage from power-on."""
    from .smb_audit import audit
    from .smb_precision import compare, prepare

    packet = result["replay"]
    check_replay(packet)
    grid = {r["picture"]: r["fixed_row"] for r in rows if "fixed_row" in r}
    job, points, sounds = prepare(opts, folder, metadata, args[0], grid, packet, metadata.pop("_poses"))
    name = job["observations"]
    if name in plan["observations"]:
        raise ValueError("duplicate position refinement stage")
    new = dict(plan, stages=plan["stages"]+[job], observations={**plan["observations"], name: points})
    (folder / "alignment.csv").rename(folder / "before-refinement.csv")
    alignment.update(movie_sha256=packet["movie_sha256"], plan_sha256=result["plan_sha256"])
    # The comparison only needs RAM and the display clock from the earlier run.
    packet["video"] = []
    final = copy(opts)
    final.auto = False
    refined = execute(final, new)
    replay = refined["replay"]
    if ((packet["rom"], result["ratnes"]) != (replay["rom"], refined["ratnes"])
            or result["stages"] != refined["stages"][:-1]):
        raise ValueError("position refinement did not reproduce its baseline")
    check_replay(replay)
    metrics = compare(folder, job, points, packet, replay, refined["stages"][-1])
    metadata.update(before_refinement=alignment, positions=dict(metrics, audio=sounds),
                    plan_sha256=identity(new))
    metadata["alignment"], _ = audit(folder, replay, *args)
    return new, refined


def automatic(opts, folder, scenes, metadata):
    from .smb_audit import audit
    from .smb_fit import extend
    first = copy(opts)
    first.probe = first.lift_probe = 0
    first.states = False
    first.pictures = True
    draft = execute(first, scenes)
    packet = draft["replay"]
    check_replay(packet)
    titles = draft.get("titles", {})
    args = scenes, metadata.pop("_digits"), opts.skip, folder.parent / "samples.rgb"
    prior, rows = audit(folder, packet, *args, initial=True, titles=titles.get("candidates", []))
    prior.update(movie_sha256=packet["movie_sha256"], plan_sha256=draft["plan_sha256"],
                 boot=draft["boot"], stages=len(draft["stages"]))
    patches = None
    if draft["stages"] and draft["stages"][0].get("method") == "track":
        from .smb_patches import survey
        patches = survey(opts, folder, metadata["capture_sha256"], packet, rows, scenes, prior)
    plan = extend(draft["plan"], packet, rows, titles, prior["opening"], patches)
    metadata.update(initial=prior, scenes_sha256=draft["scenes_sha256"], plan_sha256=identity(plan))
    stages = draft["stages"]
    software = packet["rom"], draft["ratnes"]
    del draft, titles, packet, rows, patches

    second = copy(first if opts.refine_positions else opts)
    second.auto = False
    result = execute(second, plan)
    if software != (result["replay"]["rom"], result["ratnes"]):
        raise ValueError("ROM or emulator changed between searches")
    if stages != result["stages"][:len(stages)]:
        raise ValueError("initial search did not reproduce from its measurements")
    alignment, rows = audit(folder, result["replay"], *args)
    if opts.refine_positions:
        plan, result = polish(opts, folder, args, plan, metadata, result, alignment, rows)
    else:
        metadata["alignment"] = alignment
    if not opts.pictures:
        result["replay"]["video"] = []
    return plan, result


def solve(opts, folder):
    if opts.refine_positions or opts.paired:
        try:
            from . import smb_outline
        except ModuleNotFoundError as exc:
            if exc.name != "numpy":
                raise
            flag = "--paired" if opts.paired else "--refine-positions"
            raise ValueError(flag+" requires NumPy on the video host") from exc
    if opts.guide or opts.auto or opts.measure_only:
        from .smb_screen import measure
        plan, metadata = measure(opts, folder, opts.ratnes)
        if opts.measure_only:
            dump(folder / "source.json", metadata)
            if plan and not opts.auto:
                dump(folder / "measurements.json", plan)
            return plan, None
        if opts.auto:
            plan, result = automatic(opts, folder, plan, metadata)
        else:
            result = execute(opts, plan)
        result["source"] = metadata
        return plan, result
    if opts.plan:
        plan = json.loads(opts.plan.read_bytes())
        return plan, execute(opts, plan)
    with tempfile.TemporaryFile() as scratch:
        capture = Capture(scratch)
        if opts.locate_screen:
            from .smb_screen import calibrate, first_frame, locate, preview, rectify
            estimate = locate(calibrate(opts, opts.ratnes), *first_frame(opts))
            dump(folder / "camera.json", estimate)
            with tempfile.TemporaryDirectory() as temp:
                rectify(capture, opts, estimate["crt"], temp)
            preview(folder, capture.picture(0))
        else:
            decode(capture, opts)
        plan = opening(capture, opts.skip, opts.width, opts.boot)
        metadata = dict(capture_sha256=capture.signature.hexdigest(), skip=opts.skip,
                        pictures=len(capture.index), first_picture_time=capture.origin)
        result = execute(opts, plan)
        ticks = result["stages"][0]["ticks"]
        metadata.update(compare_capture(capture, result["replay"], ticks, opts.skip))
        result["source"] = metadata
        if not opts.pictures:
            result["replay"]["video"] = []
        return plan, result


def execute(opts, plan):
    request = dict(rom=opts.rom, ratnes=opts.ratnes,
                   pictures=opts.pictures or bool(opts.video),
                   states=opts.states, probe=opts.probe,
                   lift_probe=opts.lift_probe, verbose=not opts.quiet)
    if opts.auto:
        request["scenes"] = plan
    else:
        check(plan)
        request["plan"] = plan
    if opts.builder:
        command = ["tools/builder.sh", "run", "python3", "-B", "-m", "tools.sentar.smb_worker"]
        reply = subprocess.run(command, cwd=ROOT, input=json.dumps(request, allow_nan=False).encode(),
                               stdout=subprocess.PIPE, check=True)
        result = json.loads(reply.stdout)
    else:
        result = run(request)
    if opts.auto:
        if result["scenes_sha256"] != identity(plan):
            raise ValueError("received results for a different recording survey")
        plan = result["plan"]
        check(plan)
    if plan["stages"][-1]["method"] == "polish":
        from .smb_precision import timing
        if timing(result["replay"]) != plan["stages"][-1]["timing"]:
            raise ValueError("position refinement changed the display clock")
    if result["plan_sha256"] != identity(plan):
        raise ValueError("received results for a different observation plan")
    return result


def route_main(argv):
    opts = options(argv)
    if not opts.ratnes:
        opts.ratnes = "/work/build/ratnes-dev" if opts.builder else default_ratnes_cmd(str(ROOT))[0]
    dest = opts.output
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        folder = Path(temp, "route")
        folder.mkdir()
        plan, result = solve(opts, folder)
        if result is not None:
            report = bundle(folder, plan, result)
        if dest.exists() or dest.is_symlink():
            raise ValueError("output appeared while searching")
        folder.rename(dest)
    if opts.measure_only:
        print("Measured", opts.frames, "source pictures in", dest)
        return 0
    print("Saved", dest / "replay.rnm", "with", report["rows"], "rows.")
    print("Matched all 2 KiB on", report["checked_steps"], "completed steps including reset.")
    if "identical" in report.get("source", {}):
        print("Identical decoded RGB pictures", report["source"]["identical"], "/", opts.frames)
    if "alignment" in report.get("source", {}):
        stats = report["source"]["alignment"]
        print("Recording pictures compared", stats["compared"], "/", stats["pictures"])
        if stats["pose"]["comparable"]:
            print("Clear gameplay poses within 4 px after alignment",
                  stats["pose"]["within_four"], "/", stats["pose"]["comparable"])
        for mode, check in stats.get("hud_checks", {}).items():
            print("Different readable HUD fields", mode, check["different"], "/", check["both_readable"],
                  "unreadable in replay", check["replay_unreadable"], "outside movie", check["outside"])
    if "positions" in report.get("source", {}):
        stats = report["source"]["positions"]
        print("Fixed pictures within", stats["tolerance"], "px of the blended estimate",
              stats["blended"][0], "->", stats["blended"][1], "/", stats["compared"])
    for alt in report["alternatives"]:
        print(alt["name"], "changes", alt["changes"], "rows with identical Ratnes picture and sound.")
    print(report["scope"])
    return 0
