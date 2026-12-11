"""zipstream: the streamed .zip is exactly total() bytes and every unzip reads it (Python's zipfile here)."""
import io
import os
import zipfile

from drive import zipstream


def entries(files):
    return [(n, len(d), 1795000000, (lambda d=d: iter([d[i:i + 7000] for i in range(0, len(d), 7000)]))) for n, d in files]


def test_round_trip_with_arabic_names_and_folders():
    files = [("My Files/صور/١.jpg", os.urandom(50000)), ("My Files/a b.txt", b"hello"), ("My Files/empty.bin", b""),
             ("My Files/x/y/z.mp4", os.urandom(123457))]
    e = entries(files)
    blob = b"".join(zipstream.stream(e))
    assert len(blob) == zipstream.total(e)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        assert z.testzip() is None
        assert [i.filename for i in z.infolist()] == [n for n, _ in files]
        for n, d in files:
            assert z.read(n) == d


def test_changed_file_keeps_the_promised_size():
    short = [("a.bin", 1000, 0, lambda: iter([b"x" * 400]))]
    longer = [("b.bin", 10, 0, lambda: iter([b"y" * 50]))]
    for e in (short, longer):
        blob = b"".join(zipstream.stream(e))
        assert len(blob) == zipstream.total(e)
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            assert z.testzip() is None and len(z.read(e[0][0])) == e[0][1]


def test_unreadable_file_is_padded():
    def broken():
        yield b"abc"
        raise OSError("phone gone")
    e = [("c.bin", 10, 0, broken), ("d.txt", 2, 0, lambda: iter([b"ok"]))]
    blob = b"".join(zipstream.stream(e))
    assert len(blob) == zipstream.total(e)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        assert z.read("c.bin") == b"abc" + b"\0" * 7 and z.read("d.txt") == b"ok"


def test_zip64_fields_for_big_files():
    """A 4 GB+ file gets ZIP64 sizes; checked from the headers (no 4 GB of data)."""
    big = 5 * 1024 ** 3
    e = [("big.mkv", big, 0, lambda: iter(())), ("after.txt", 3, 0, lambda: iter([b"abc"]))]
    assert zipstream.total(e) > big
    lay, cd_off = zipstream._layout(e)
    assert lay[0][5] is True and lay[1][5] is False and lay[1][4] > zipstream.LIMIT
    c = zipstream._central(lay[1][0], 3, 0, 0, lay[1][4])
    assert b"\x01\x00\x08\x00" in c                         # zip64 extra with only the offset
    assert zipstream._end(2, 100, cd_off)[:4] == b"PK\x06\x06"
