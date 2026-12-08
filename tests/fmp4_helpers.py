"""Builders for minimal fragmented-MP4 boxes used by the live tests."""
import struct

NON_SYNC = 0x01010000  # depends on others + non-sync sample
SYNC = 0x02000000      # depends on no other sample (keyframe)


def box(kind: str, payload: bytes = b"") -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind.encode() + payload


def full_box(kind: str, flags: int, payload: bytes = b"") -> bytes:
    return box(kind, struct.pack(">I", flags & 0xFFFFFF) + payload)


def moof(first_flags: int | None = None, default_flags: int | None = None,
         seq: int = 1) -> bytes:
    tfhd_flags, tfhd_payload = 0x020000, struct.pack(">I", 1)  # default-base-is-moof, track 1
    if default_flags is not None:
        tfhd_flags |= 0x020
        tfhd_payload += struct.pack(">I", default_flags)
    trun_flags, trun_payload = 0x001, struct.pack(">Ii", 1, 0)  # 1 sample, data offset
    if first_flags is not None:
        trun_flags |= 0x004
        trun_payload += struct.pack(">I", first_flags)
    traf = box("traf", full_box("tfhd", tfhd_flags, tfhd_payload)
               + full_box("tfdt", 0, struct.pack(">I", seq))
               + full_box("trun", trun_flags, trun_payload))
    return box("moof", full_box("mfhd", 0, struct.pack(">I", seq)) + traf)


INIT = box("ftyp", b"isom\x00\x00\x02\x00") + box("moov", box("mvhd", b"\x00" * 20))


def frag(key: bool, seq: int) -> bytes:
    return moof(first_flags=SYNC if key else NON_SYNC, seq=seq) + box("mdat", bytes([seq]) * 10)
