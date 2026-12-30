"""Measure a run in a single pass. Only rectified pictures reach the detector."""
from __future__ import annotations

from array import array
import base64
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

from .capture import decode, read_frames, timestamps
from .replay import ROOT
from .smb_export import dump
from .smb_guide import build, check_camera, review
from .smb_templates import templates


class Stream:
    """The decoder's append-only interface. Never spool a full raw video."""
    preceding = False
    origin = None

    def __init__(self, stream):
        self.stream = stream
        self.index = []
        self.signature = sha256()
        self.rgb = sha256()

    def append(self, seconds, frame):
        if not self.index:
            self.opening = frame
        self.index.append(seconds)
        self.signature.update(struct.pack("<d", seconds))
        self.signature.update(frame)
        self.rgb.update(frame)
        self.stream.write(frame)


def preview(folder, rgb):
    if len(rgb) != 256 * 240 * 3:
        raise ValueError("incomplete rectified opening")
    (folder / "opening.ppm").write_bytes(b"P6\n256 240\n255\n" + rgb)


def project(x, y, model):
    """Map a normalized point on the NES screen to pixels in the camera."""
    terms = (1, x, y, x*y, x*x, y*y, x*x*x, x*x*y, x*y*y, y*y*y)
    return [sum(a*b for a, b in zip(c, terms)) for c in model]


def maps(crt, scratch, factor=3):
    left, top, right, bottom = crt["box"]
    axes = [array("H"), array("H")]
    for v in range(240 * factor):
        y = ((v + .5) / factor - 120) / 120
        for u in range(256 * factor):
            x = ((u + .5) / factor - 128) / 128
            a, b = project(x, y, crt["model"])
            axes[0].append(int(a) if left <= a < right else 65535)
            axes[1].append(int(b) if top <= b < bottom else 65535)
    inputs = []
    for label, axis in zip("xy", axes):
        if sys.byteorder != "little":
            axis.byteswap()
        path = Path(scratch, label + ".map")
        path.write_bytes(axis.tobytes())
        inputs.extend(["-f", "rawvideo", "-pixel_format", "gray16le", "-video_size",
                       f"{256*factor}x{240*factor}", "-framerate", "30", "-i", str(path)])
    return inputs


def rectify(sink, opts, crt, temp):
    if opts.raw or opts.crop or opts.corners or opts.overscan or opts.scale_filter != "area":
        raise ValueError("a CRT model replaces the raw, crop, corners and scale options")
    path = Path(opts.video).resolve(strict=True)
    if not path.is_file():
        raise ValueError("video must be a regular file")
    pts = None
    if opts.fps is None:
        times = timestamps(str(path), opts.skip, opts.frames, relative=False)
        if not times or opts.frames is not None and len(times) != opts.frames:
            raise ValueError("not enough source timestamps for this guide")
        sink.origin = times[0]
        pts = [t - times[0] for t in times]
    elif opts.fps:
        sink.origin = opts.skip / opts.fps
    end = "" if opts.frames is None else f":end_frame={opts.skip + opts.frames}"
    filters = (f"[0:v:0]trim=start_frame={opts.skip}{end},"
               "setpts=PTS-STARTPTS,scale=in_color_matrix=bt601:out_range=full,format=gbrp[cam];"
               "[cam][1:v][2:v]remap,scale=256:240:flags=area,format=rgb24[out]")
    cmd = ["ffmpeg", "-nostdin", "-xerror", "-v", "error", "-threads", "3", "-i", str(path),
           *maps(crt, temp), "-filter_complex_threads", "3", "-filter_complex", filters,
           "-map", "[out]", "-threads", "1", "-fps_mode", "passthrough"]
    if opts.frames:
        cmd += ["-frames:v", str(opts.frames)]
    cmd += ["-f", "rawvideo", "pipe:1"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            read_frames(sink, proc.stdout, opts, pts)
        except BaseException:
            proc.kill()
            raise
        if proc.wait():
            raise ValueError("could not rectify the recording")


def calibrate(opts, ratnes):
    if not opts.builder:
        return templates(opts.rom, [ratnes], opts.locate_screen)
    cmd = ["tools/builder.sh", "run", "python3", "-B", "-m", "tools.sentar.smb_templates",
           opts.rom, ratnes]
    if opts.locate_screen:
        cmd.append("--camera")
    return json.loads(subprocess.check_output(cmd, cwd=ROOT))


def first_frame(opts):
    path = Path(opts.video).resolve(strict=True)
    if not path.is_file():
        raise ValueError("video must be a regular file")
    filters = f"trim=start_frame={opts.skip},scale=in_color_matrix=bt601:out_range=full,format=rgb24"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-map", "0:v:0",
           "-vf", filters, "-frames:v", "1", "-c:v", "ppm", "-f", "image2pipe", "pipe:1"]
    data = subprocess.check_output(cmd)
    match = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\n", data)
    if not match:
        raise ValueError("missing the first 1-1 picture")
    width, height = map(int, match.groups())
    if max(width, height) > 65535 or width * height > 4096 * 2160:
        raise ValueError("for recordings larger than 4K use --crop or --corners")
    return width, height, data[match.end():]


def locate(bank, w, h, pixels, quiet=False):
    reference = base64.b64decode(bank.pop("opening"), validate=True)
    cmd = ["node", str(Path(__file__).with_name("smb_camera.js")), str(w), str(h)]
    data = subprocess.check_output(cmd, input=reference + pixels,
                                   stderr=subprocess.PIPE if quiet else None)
    estimate = json.loads(data)
    check_camera(estimate["crt"])
    return estimate


def observe(opts, guide, bank, temp, samples=None):
    config, target = Path(temp, "config.json"), Path(temp, "rows.jsonl")
    dump(config, dict(bank, origin=guide.get("origin", 0), frames=opts.frames,
                      windows=guide.get("windows", [])))
    cmd = ["node", str(Path(__file__).with_name("smb_observe.js")), str(config), str(target)]
    if samples is not None:
        cmd.append(str(samples))
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        sink = Stream(proc.stdin)
        try:
            if "crt" in guide:
                rectify(sink, opts, guide["crt"], temp)
            else:
                decode(sink, opts)
            proc.stdin.close()
        except BaseException:
            proc.kill()
            raise
        if proc.wait():
            raise ValueError("pose detector failed")
    with target.open("rb") as file:
        rows = [json.loads(line) for line in file]
    if len(rows) != len(sink.index):
        raise ValueError("detector and decoder picture counts differ")
    return sink, rows


def extras(opts, folder, scenes, rows, meta):
    from .smb_sparse import eligible
    paired = getattr(opts, "paired", False)
    if paired:
        for scene in scenes:
            scene["paired"] = True
    if eligible(scenes) and meta["first_picture_time"] is not None and not opts.raw:
        from .smb_cues import measure as sound_cues
        meta["sound_cues"] = sound_cues(scenes, opts.video, meta["first_picture_time"])
    if paired:
        from .smb_foreground import measure as motion
        from .smb_trajectory import track
        positions = motion(opts, folder, meta["capture_sha256"], scenes)
        meta["paired"] = track(scenes, rows, positions)
    if meta.get("sound_cues", {}).get("peaks"):
        from .smb_pipe_sound import measure as pipe_sounds
        from .smb_strokes import measure as strokes
        meta["swim_sound"] = strokes(scenes, opts.video, meta["first_picture_time"])
        meta["pipe_sound"] = pipe_sounds(scenes, opts.video, meta["first_picture_time"])


def measure(opts, folder, ratnes):
    automatic = getattr(opts, "auto", False)
    guide = (json.loads(opts.guide.read_bytes()) if opts.guide
             else dict(version=1, frames=opts.frames, origin=opts.skip))
    if not automatic:
        review(guide, opts.measure_only)
    if opts.frames and opts.frames != guide["frames"]:
        raise ValueError("guide and --frames disagree on source length")
    opts.frames = guide["frames"]
    if "crt" in guide and opts.locate_screen:
        raise ValueError("--locate-screen replaces a precomputed CRT calibration")
    bank = calibrate(opts, ratnes)
    selection = None
    if not automatic:
        bank.pop("projectile", None)
    if opts.locate_screen:
        if getattr(opts, "find_attempt", False):
            from .smb_attempt import find
            estimate, selection = find(opts, bank)
            bank.pop("opening")
            opts.skip = selection["first"]
            opts.frames = selection["last"]-opts.skip+1
            guide.update(origin=opts.skip, frames=opts.frames)
        elif automatic:
            from .smb_attempt import clip_camera
            estimate = clip_camera(opts, bank)
            bank.pop("opening")
        else:
            estimate = locate(bank, *first_frame(opts))
        guide["crt"] = estimate["crt"]
        dump(folder / "camera.json", estimate)
        if not opts.quiet:
            print("sentar screen fit", sum(estimate["quadrants"]), "matching patches", file=sys.stderr)
    samples = folder.parent / "samples.rgb" if automatic and not opts.measure_only else None
    with tempfile.TemporaryDirectory() as temp:
        sink, rows = observe(opts, guide, bank, temp, samples)
    if opts.locate_screen:
        preview(folder, sink.opening)
    labels = json.dumps(bank, sort_keys=True).encode("ascii")
    meta = dict(mode="guided", skip=opts.skip, pictures=len(rows), first_picture_time=sink.origin,
                capture_sha256=sink.signature.hexdigest(), rgb_sha256=sink.rgb.hexdigest(),
                template_sha256=sha256(labels).hexdigest())
    with gzip.open(folder / "features.jsonl.gz", "xt", encoding="ascii") as output:
        for t, row in zip(sink.index, rows):
            row["seconds"] = t if t >= 0 else None
            output.write(json.dumps(row, separators=(",", ":")) + "\n")
    if automatic:
        from .smb_scenes import survey
        opts.frames = len(rows)
        scenes = survey(rows)
        meta.update(mode="automatic", rooms=[g["level"] for g in scenes])
        if selection:
            meta["selection"] = selection
        extras(opts, folder, scenes, rows, meta)
        if samples is not None:
            meta["_digits"] = bank["glyphs"][:10]
            if getattr(opts, "refine_positions", False):
                meta["_poses"] = bank["poses"]
        dump(folder / "scenes.json", scenes)
        return scenes, meta
    dump(folder / "guide.json", guide)
    return build(guide, rows), meta
