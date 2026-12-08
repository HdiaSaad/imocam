import struct

from imocam.fmp4 import BoxSplitter, FragmentAssembler, is_keyframe
from tests.fmp4_helpers import INIT, NON_SYNC, SYNC, box, frag, moof


def test_splitter_reassembles_across_any_chunking():
    boxes = [box("ftyp", b"isom"), box("moov", b"m" * 30), moof(SYNC), box("mdat", b"d" * 17)]
    stream = b"".join(boxes)
    for size in range(1, len(stream) + 1):
        s, out = BoxSplitter(), []
        for i in range(0, len(stream), size):
            out += s.feed(stream[i:i + size])
        assert [b for _, b in out] == boxes, size
        assert [t for t, _ in out] == ["ftyp", "moov", "moof", "mdat"]


def test_assembler_emits_init_then_frags():
    f1, f2 = frag(True, 1), frag(False, 2)
    a = FragmentAssembler()
    assert a.feed(INIT + f1 + f2) == [("init", INIT), ("frag", f1), ("frag", f2)]


def test_keyframe_from_trun_first_sample_flags():
    assert is_keyframe(moof(first_flags=SYNC))
    assert not is_keyframe(moof(first_flags=NON_SYNC))


def test_keyframe_from_tfhd_default_flags():
    assert not is_keyframe(moof(default_flags=NON_SYNC))
    assert is_keyframe(moof(default_flags=SYNC))


def test_keyframe_without_flags_is_true():
    assert is_keyframe(moof())


def test_largesize_box():
    payload = b"x" * 5
    big = struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", 16 + len(payload)) + payload
    assert BoxSplitter().feed(big + box("free")) == [("mdat", big), ("free", box("free"))]
