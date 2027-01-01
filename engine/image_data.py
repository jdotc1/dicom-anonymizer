"""Empties what a compressed image can carry beside the image: comments, application data and text boxes.

JPEG, JPEG-LS and JPEG 2000 images have places for free text and for data of the program that wrote them, and bytes can
follow the data of an RLE image. Such parts are overwritten with zeros of the same length, so the coded image, the division into frames and fragments and the offset
tables stay as they are. It knows nothing about DICOM files: engine.py passes the value of the Pixel Data.
"""
import re

import pydicom.uid

JPEG = frozenset(map(str, pydicom.uid.JPEGTransferSyntaxes + pydicom.uid.JPEGLSTransferSyntaxes))
JPEG_2000 = frozenset(map(str, pydicom.uid.JPEG2000TransferSyntaxes))      # with high-throughput JPEG 2000
RLE = str(pydicom.uid.RLELossless)
SEARCHED = JPEG | JPEG_2000 | {RLE}

_ITEM, _END = b'\xfe\xff\x00\xe0', b'\xfe\xff\xdd\xe0'
# The next marker behind coded JPEG data: not a stuffed byte, a restart marker or a fill byte.
_MARKER = re.compile(rb'\xff[\x80-\xcf\xd8-\xfe]')
# Application data that decoders need: (marker, its first bytes, how many bytes stay). These hold the resolution without
# the preview image, the colour transform of Adobe files and that of JPEG-LS files.
_NEEDED = ((0xE0, b'JFIF\0', 14), (0xEE, b'Adobe', 12), (0xE8, b'mrfx', 5))
_BOXES = {b'jP  ', b'ftyp', b'jp2h', b'jp2c'}
_HEADER_BOXES = {b'ihdr', b'bpcc', b'colr', b'pclr', b'cmap', b'cdef', b'res '}


class UnreadableImage(ValueError):
    """The compressed image does not have the structure of its format."""


class SurplusFrames(UnreadableImage):
    """The image data holds more frames than the file declares."""


def _blank(data, start, stop):
    data[start:stop] = bytes(max(0, stop - start))


def _segment(data, at, stop):
    """The end of a marker segment whose length stands at this place."""
    length = int.from_bytes(data[at:at + 2], 'big')
    if length < 2 or at + length > stop:
        raise UnreadableImage
    return at + length


def _clean_jpeg(data):
    if data[:2] != b'\xff\xd8':
        raise UnreadableImage
    at = 2
    while at < len(data):
        if data[at] != 0xFF:
            raise UnreadableImage
        while at < len(data) and data[at] == 0xFF:
            at += 1
        if at == len(data):
            return
        code, at = data[at], at + 1
        if code == 0xD9:                                    # the end of the image
            return _blank(data, at, len(data))
        if code == 0x01 or 0xD0 <= code <= 0xD7:            # markers without a segment
            continue
        if code < 0xC0 or code == 0xD8:
            raise UnreadableImage
        stop = _segment(data, at, len(data))
        if code == 0xFE or 0xE0 <= code <= 0xEF:
            keep = next((size for marker, start, size in _NEEDED if marker == code and data[at + 2:stop].startswith(start)), 0)
            _blank(data, min(at + 2 + keep, stop), stop)
        at = stop
        if code == 0xDA:                                    # coded data follows
            marker = _MARKER.search(data, at)
            if marker is None:                              # without the marker for the end of the image
                return
            at = marker.start()


def _clean_codestream(data, at, stop):
    """One JPEG 2000 codestream. Only its headers have places for text; the coded data is passed over."""
    if data[at:at + 2] != b'\xff\x4f':
        raise UnreadableImage
    at, part_end = at + 2, None
    while at + 2 <= stop:
        marker = int.from_bytes(data[at:at + 2], 'big')
        if marker == 0xFFD9:                                # the end of the codestream
            return _blank(data, at + 2, stop)
        if marker == 0xFF93:                                # the coded data of one tile part
            if part_end is None or part_end < at + 2:
                raise UnreadableImage
            at, part_end = part_end, None
            continue
        if marker < 0xFF4F:
            raise UnreadableImage
        end = _segment(data, at + 2, stop)
        if marker == 0xFF90:
            length = int.from_bytes(data[at + 6:at + 10], 'big')
            if length:
                part_end = min(at + length, stop)
            else:                                           # the last tile part reaches to the end of the codestream
                found = data.rfind(b'\xff\xd9', end, stop)
                part_end = stop if found < 0 else found
        elif marker == 0xFF64:                              # a comment
            _blank(data, at + 4, end)
        at = end


def _clean_boxes(data, at, stop, known):
    """The boxes of a JP2 file, which some programs store instead of the codestream alone."""
    streams = 0
    while at < stop and any(data[at:stop]):
        size, kind, head = int.from_bytes(data[at:at + 4], 'big'), bytes(data[at + 4:at + 8]), 8
        if size == 1:
            size, head = int.from_bytes(data[at + 8:at + 16], 'big'), 16
        elif size == 0:
            size = stop - at
        end = at + size
        if size < head or end > stop:
            raise UnreadableImage
        if kind not in known:
            data[at + 4:at + 8] = b'free'
            _blank(data, at + head, end)
        elif kind == b'jp2h':
            _clean_boxes(data, at + head, end, _HEADER_BOXES)
        elif kind == b'jp2c':
            _clean_codestream(data, at + head, end)
            streams += 1
        at = end
    return streams


def _clean_jpeg_2000(data):
    if data[4:8] != b'jP  ':
        _clean_codestream(data, 0, len(data))
    elif not _clean_boxes(data, 0, len(data), _BOXES):
        raise UnreadableImage


def _clean_rle(data, size, segments):
    """One RLE frame: a header with the number of segments and where they start, then the segments of size bytes each."""
    count = int.from_bytes(data[:4], 'little')
    if count != segments:
        raise UnreadableImage
    starts = [int.from_bytes(data[at:at + 4], 'little') for at in range(4, 4 + 4 * count, 4)]
    if len(data) < 64 or not 1 <= count <= 15 or not size or starts[0] < 64 or starts != sorted(set(starts)):
        raise UnreadableImage
    _blank(data, 4 + 4 * count, starts[0])
    for start, stop in zip(starts, [*starts[1:], len(data)]):
        at, left = start, size
        while left > 0:
            if at >= stop:
                raise UnreadableImage
            code = data[at]
            if code < 128:                                  # code + 1 bytes as they are
                _blank(data, min(at + 1 + left, stop), min(at + code + 2, stop))      # more than the segment holds
                at, left = at + code + 2, left - code - 1
            else:                                           # one byte, 257 - code times; 128 means nothing
                at, left = at + (1 if code == 128 else 2), left - (0 if code == 128 else 257 - code)
        if at > stop:
            raise UnreadableImage
        _blank(data, at, stop)


def _fragments(value):
    """Where the content of each item stands; the first one is the offset table."""
    found, at = [], 0
    while at + 8 <= len(value) and value[at:at + 4] == _ITEM:
        end = at + 8 + int.from_bytes(value[at + 4:at + 8], 'little')
        if end > len(value):
            raise UnreadableImage
        found.append((at + 8, end))
        at = end
    if len(found) < 2 or value[at:at + 4] not in (b'', _END):
        raise UnreadableImage
    return found


def _ends(value, end):
    """Whether an image ends in the last bytes before this place. JPEG and JPEG 2000 have the same marker for it."""
    return value.rfind(b'\xff\xd9', max(0, end - 10), end) >= 0


def _frames(value, frames, starts, rle=False):
    """The fragments of each frame."""
    table, *fragments = _fragments(value)
    if frames == 1:
        # The next image can only begin in a fragment of its own, behind the end of the one before.
        for (_, end), (start, _) in zip(fragments, fragments[1:]):
            if _ends(value, end) and value[start:start + 2] in (b'\xff\xd8', b'\xff\x4f'):
                raise SurplusFrames
            if rle and value[start:start + 8] == value[fragments[0][0]:fragments[0][0] + 8]:
                raise SurplusFrames
        return [fragments]
    if len(fragments) < frames:
        raise UnreadableImage
    if len(fragments) == frames:
        return [[fragment] for fragment in fragments]
    if not starts:
        starts = [int.from_bytes(value[at:at + 4], 'little') for at in range(*table, 4)]
    if starts:
        starts = {fragments[0][0] + offset for offset in starts}
        first = [index for index, (start, _) in enumerate(fragments) if start in starts]
    else:                                                   # no offset table: a frame ends with its last marker
        first = [0, *(index for index, (_, end) in enumerate(fragments[:-1], 1) if _ends(value, end))]
    if len(first) > frames:
        raise SurplusFrames
    if len(first) != frames or first[0]:
        raise UnreadableImage
    return [fragments[start:stop] for start, stop in zip(first, [*first[1:], len(fragments)])]


def cleaned(value, syntax, frames=1, starts=(), size=0, segments=0):
    """The encapsulated image data without anything but the images; the same object if there is nothing to remove.

    starts: where the frames begin, from the extended offset table. size, segments: rows times columns and bytes per pixel, for RLE.
    Raises UnreadableImage if the structure cannot be followed, because then nobody can tell what the data holds.
    """
    clean_frame = _clean_jpeg if syntax in JPEG else _clean_jpeg_2000 if syntax in JPEG_2000 else lambda data: _clean_rle(data, size, segments)
    result = None
    for fragments in _frames(value, frames, starts, syntax == RLE):
        before = b''.join(value[start:stop] for start, stop in fragments)
        data = bytearray(before)
        clean_frame(data)
        if data != before:
            result = bytearray(value) if result is None else result
            at = 0
            for start, stop in fragments:
                result[start:stop] = data[at:at + stop - start]
                at += stop - start
    return value if result is None else bytes(result)
