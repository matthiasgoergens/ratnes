"""Reads a cartridge image: iNES and NES 2.0, from a file, a zip with one image in it, or ZIP:MEMBER.

The rules are those of crates/cart/src/ines.rt, field by field; tests/test_kit.py compares the two.

https://www.nesdev.org/wiki/INES
https://www.nesdev.org/wiki/NES_2.0
"""
import hashlib
import os
import zipfile
from typing import NamedTuple

PRG_UNIT, CHR_UNIT, TRAINER = 0x4000, 0x2000, 512


class ImageError(ValueError):
    """The file is no image that `ratnes` would load."""


class Image(NamedTuple):
    mapper: int
    submapper: int
    prg: bytes
    chr: bytes          # CHR ROM; empty if the board has RAM there
    mirroring: str      # "horizontal", "vertical" or "four"
    battery: bool
    region: str         # "ntsc", "pal" or "dendy"
    prg_ram: int        # bytes, as the header says or implies
    prg_nvram: int
    chr_ram: int
    chr_nvram: int
    trainer: bytes
    nes2: bool
    sha256: str         # of the whole file, header included, as in an .rnm movie
    name: str


def _rom_size(low, high, unit):
    if high != 0x0F:
        return (high << 8 | low) * unit
    return (1 << (low >> 2)) * ((low & 3) * 2 + 1)


def _ram_size(nibble):
    if nibble == 15:
        raise ImageError("a RAM size that NES 2.0 keeps reserved")
    return 64 << nibble if nibble else 0


def _nes2(d):
    return dict(
        mapper=d[6] >> 4 | d[7] & 0xF0 | (d[8] & 15) << 8, submapper=d[8] >> 4,
        region={1: "pal", 3: "dendy"}.get(d[12] & 3, "ntsc"),
        prg_ram=_ram_size(d[10] & 15), prg_nvram=_ram_size(d[10] >> 4),
        chr_ram=_ram_size(d[11] & 15), chr_nvram=_ram_size(d[11] >> 4), nes2=True,
    ), _rom_size(d[4], d[9] & 15, PRG_UNIT), _rom_size(d[5], d[9] >> 4, CHR_UNIT)


def _ines(d):
    # Old tools wrote text over the end of the header: then only the low half of the mapper counts.
    clean = not d[7] & 0x0C and not any(d[12:16])
    ram = (d[8] or 1) * 0x2000 if clean else 0x2000
    battery = bool(d[6] & 2)
    return dict(
        mapper=d[6] >> 4 | (d[7] & 0xF0 if clean else 0), submapper=0,
        region="pal" if clean and d[9] & 1 else "ntsc",
        prg_ram=0 if battery else ram, prg_nvram=ram if battery else 0,
        chr_ram=0 if d[5] else 0x2000, chr_nvram=0, nes2=False,
    ), d[4] * PRG_UNIT, d[5] * CHR_UNIT


def parse(data, name=""):
    """The image in a file's bytes."""
    if len(data) < 16:
        raise ImageError("shorter than a header")
    if data[:4] != b"NES\x1a":
        raise ImageError("not an iNES image")
    start = 16 + (TRAINER if data[6] & 4 else 0)
    if data[7] & 0x0C == 8:
        fields, prg, chars = _nes2(data)
        if start + prg + chars > len(data):  # garbage in byte 7 of an older header
            fields, prg, chars = _ines(data)
    else:
        fields, prg, chars = _ines(data)
    if not prg:
        raise ImageError("no PRG ROM")
    if start + prg + chars > len(data):
        raise ImageError("the file ends before its ROM does")
    mirroring = "four" if data[6] & 8 or fields["mapper"] in (99, 186) else "vertical" if data[6] & 1 else "horizontal"
    return Image(prg=bytes(data[start:start + prg]), chr=bytes(data[start + prg:start + prg + chars]),
                 mirroring=mirroring, battery=bool(data[6] & 2), trainer=bytes(data[16:start]),
                 sha256=hashlib.sha256(data).hexdigest(), name=name, **fields)


def load(spec):
    """The bytes and the name of an image: FILE.nes, a zip with exactly one image, or FILE.zip:MEMBER."""
    spec = os.fspath(spec)
    at = spec.lower().rfind(".zip:")
    if at >= 0 and not os.path.exists(spec):
        with zipfile.ZipFile(spec[:at + 4]) as z:
            return z.read(spec[at + 5:]), spec[at + 5:]
    if spec.lower().endswith(".zip"):
        with zipfile.ZipFile(spec) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".nes")]
            if len(names) != 1:
                raise ImageError("%s holds %d images; name one as FILE.zip:MEMBER" % (spec, len(names)))
            return z.read(names[0]), names[0]
    with open(spec, "rb") as f:
        return f.read(), os.path.basename(spec)


def read(spec):
    """The image that a file, a zip or ZIP:MEMBER holds."""
    return parse(*load(spec))
