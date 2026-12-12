"""A music file as two parts: the head (tags, cover art, embedded lyrics) and the audio after it.

Tag-only sync rests on this: when only the tags of a song changed, its audio part is byte for byte the same,
so a device that has the song can rebuild the new file from the new head and the audio it already has,
and check the result against the file's SHA-256 before using it.

FLAC: an optional ID3v2 tag, "fLaC", then metadata blocks (tags and pictures among them); the audio frames
follow the last block. Ogg Opus: the pages holding the OpusHead and OpusTags packets; audio pages follow.
When bigger tags need more pages, the audio pages get new page numbers (and so new page checksums): their
audio fingerprint leaves those two fields out, and a rebuild renumbers them and recomputes the checksums.
Other formats have no head here: they are always downloaded whole.
"""

import hashlib
import zlib

_REV8 = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def ogg_crc(page):
    """The Ogg page checksum (CRC-32, polynomial 0x04C11DB7, not reflected), computed with zlib's fast CRC
    on bit-reversed bytes. page has its checksum field zeroed."""
    raw = zlib.crc32(page.translate(_REV8), 0xFFFFFFFF) ^ 0xFFFFFFFF
    return int(f"{raw:032b}"[::-1], 2)


def _ogg_pages(data, pos=0):
    """(start, end) of each Ogg page in data from pos on."""
    while pos + 27 <= len(data):
        if data[pos:pos + 4] != b"OggS":
            raise ValueError("broken Ogg page")
        nsegs = data[pos + 26]
        end = pos + 27 + nsegs + sum(data[pos + 27:pos + 27 + nsegs])
        if end > len(data):
            raise ValueError("cut-off Ogg page")
        yield pos, end
        pos = end

TAGGED = (".flac", ".opus", ".ogg")


def head_length(f):
    """Where the audio starts in an open binary file (read from its start), or None when unknown."""
    f.seek(0)
    start = 0
    magic = f.read(10)
    if magic[:3] == b"ID3" and len(magic) == 10:          # ID3v2 in front of a FLAC: part of the head
        size = (magic[6] << 21) | (magic[7] << 14) | (magic[8] << 7) | magic[9]
        start = 10 + size + (10 if magic[5] & 0x10 else 0)
        f.seek(start)
        magic = f.read(4)
    if magic[:4] == b"fLaC":
        pos = start + 4
        f.seek(pos)
        while True:
            h = f.read(4)
            if len(h) < 4:
                return None
            last, length = h[0] & 0x80, int.from_bytes(h[1:4], "big")
            pos += 4 + length
            f.seek(pos)
            if last:
                return pos
    if magic[:4] == b"OggS":
        return _ogg_head(f)
    return None


def _ogg_head(f):
    """End of the page that completes the second packet (OpusTags or the Vorbis comment)."""
    f.seek(0)
    pos, packets = 0, 0
    while True:
        h = f.read(27)
        if len(h) < 27 or h[:4] != b"OggS":
            return None
        nsegs = h[26]
        table = f.read(nsegs)
        if len(table) < nsegs:
            return None
        packets += sum(1 for s in table if s < 255)
        pos += 27 + nsegs + sum(table)
        f.seek(pos)
        if packets >= 2:
            return pos


def hashes(path, check=None):
    """(SHA-256 of the whole file, SHA-256 of its audio part or "" when it has no head here), in one read.
    For Ogg, the audio pages are hashed without their page numbers and checksums."""
    whole = hashlib.sha256()
    audio = hashlib.sha256()
    with open(path, "rb") as f:
        head = head_length(f) if str(path).lower().endswith(TAGGED) else None
        f.seek(0)
        if head is not None and f.read(4) == b"OggS":         # Opus files are small: read at once
            f.seek(0)
            data = f.read()
            whole.update(data)
            try:
                for start, end in _ogg_pages(data, head):
                    page = bytearray(data[start:end])
                    page[18:26] = bytes(8)
                    audio.update(page)
            except ValueError:
                return whole.hexdigest(), ""
            return whole.hexdigest(), audio.hexdigest()
        f.seek(0)
        done = 0
        while chunk := f.read(1 << 20):
            whole.update(chunk)
            if head is not None:
                if done >= head:
                    audio.update(chunk)
                elif done + len(chunk) > head:
                    audio.update(chunk[head - done:])
            done += len(chunk)
            if check:
                check()
    return whole.hexdigest(), audio.hexdigest() if head is not None else ""


def read_head(path):
    """The head bytes of a file, or None when it has none here."""
    if not str(path).lower().endswith(TAGGED):
        return None
    with open(path, "rb") as f:
        n = head_length(f)
        if n is None:
            return None
        f.seek(0)
        return f.read(n)


def rebuild(local, head, out):
    """Write head + the audio part of local into out. Returns (sha256 of out, its size). The caller compares
    the checksum with the one the main PC sent before using out."""
    h = hashlib.sha256()
    size = 0
    with open(local, "rb") as src, open(out, "wb") as dst:
        n = head_length(src)
        if n is None:
            raise ValueError("no audio part found")
        dst.write(head)
        h.update(head)
        size += len(head)
        if head[:4] == b"OggS":
            seq = sum(1 for _ in _ogg_pages(head))         # audio pages are numbered after the head's
            src.seek(0)
            data = src.read()
            for start, end in _ogg_pages(data, n):
                page = bytearray(data[start:end])
                page[18:22] = seq.to_bytes(4, "little")
                page[22:26] = bytes(4)
                page[22:26] = ogg_crc(bytes(page)).to_bytes(4, "little")
                dst.write(page)
                h.update(page)
                size += len(page)
                seq += 1
            return h.hexdigest(), size
        src.seek(n)
        while chunk := src.read(1 << 20):
            dst.write(chunk)
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size

