"""Just enough fragmented-MP4 parsing for the live relay: cut ffmpeg's output into the
init segment and per-frame fragments, and tell which fragments start on a keyframe."""
from __future__ import annotations

import struct

NON_SYNC_BIT = 0x00010000  # ISO 14496-12 sample_is_non_sync_sample


class BoxSplitter:
    """Returns each complete top-level box as (type, whole box bytes)."""

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[tuple[str, bytes]]:
        self._buf += data
        out, off = [], 0
        while len(self._buf) - off >= 8:
            size, kind = struct.unpack_from(">I4s", self._buf, off)
            if size == 1:  # 64-bit largesize follows the type
                if len(self._buf) - off < 16:
                    break
                size = struct.unpack_from(">Q", self._buf, off + 8)[0]
            if size < 8:
                raise ValueError(f"bad MP4 box size {size}")
            if len(self._buf) - off < size:
                break
            out.append((kind.decode("latin-1"), bytes(self._buf[off:off + size])))
            off += size
        del self._buf[:off]
        return out


class FragmentAssembler:
    """Yields ("init", ftyp+moov) once, then ("frag", moof+mdat) per fragment."""

    def __init__(self):
        self._split = BoxSplitter()
        self._init = b""
        self._moof = b""

    def feed(self, data: bytes) -> list[tuple[str, bytes]]:
        out = []
        for kind, b in self._split.feed(data):
            if kind == "ftyp":
                self._init = b
            elif kind == "moov":
                out.append(("init", self._init + b))
                self._init = b""
            elif kind == "moof":
                self._moof = b
            elif kind == "mdat" and self._moof:
                out.append(("frag", self._moof + b))
                self._moof = b""
        return out


def _children(data: bytes, start: int, end: int):
    off = start
    while off + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, off)
        if size < 8 or off + size > end:
            return
        yield kind, off + 8, off + size
        off += size


def _first_sample_flags(moof: bytes) -> int | None:
    for kind, start, end in _children(moof, 8, len(moof)):
        if kind != b"traf":
            continue
        default = None
        for k, s, e in _children(moof, start, end):
            flags = struct.unpack_from(">I", moof, s)[0] & 0xFFFFFF
            if k == b"tfhd":
                pos = s + 8  # version/flags, track_ID
                for bit, width in ((0x001, 8), (0x002, 4), (0x008, 4), (0x010, 4)):
                    if flags & bit:
                        pos += width
                if flags & 0x020 and pos + 4 <= e:
                    default = struct.unpack_from(">I", moof, pos)[0]
            elif k == b"trun":
                pos = s + 8  # version/flags, sample_count
                if flags & 0x001:
                    pos += 4
                if flags & 0x004:
                    return struct.unpack_from(">I", moof, pos)[0]
                if flags & 0x400:
                    pos += 4 * bool(flags & 0x100) + 4 * bool(flags & 0x200)
                    return struct.unpack_from(">I", moof, pos)[0]
        return default
    return None


def is_keyframe(moof: bytes) -> bool:
    """True if the fragment's first sample is a sync sample (or nothing says otherwise)."""
    try:
        flags = _first_sample_flags(moof)
    except struct.error:
        return True
    return flags is None or not flags & NON_SYNC_BIT
