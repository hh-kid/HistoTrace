"""Container integrity checks before decoding PNG and JPEG inputs."""

from struct import Struct
from zlib import crc32, decompressobj, error as ZlibError


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_CHUNK_HEADER = Struct(">I4s")
_CHUNK_CRC = Struct(">I")
_DIMENSIONS = Struct(">II")
_JPEG_SEGMENT_LENGTH = Struct(">H")


def _complete_image_stream(chunks: list[memoryview], limit: int) -> bool:
    stream = decompressobj()
    decoded_bytes = 0
    try:
        for chunk in chunks:
            for offset in range(0, len(chunk), 128 * 1024):
                pending = chunk[offset:offset + 128 * 1024]
                while pending:
                    decoded_bytes += len(stream.decompress(pending, 1024 * 1024))
                    if decoded_bytes > limit:
                        return False
                    if stream.eof:
                        # PNG permits unused bytes after the zlib stream in the final IDAT.
                        return True
                    pending = stream.unconsumed_tail
    except ZlibError:
        return False
    return False


def png_integrity_error(data: bytes, max_pixels: int) -> str | None:
    """Check the chunk stream after the caller has recognized the PNG signature."""
    raw = memoryview(data)
    offset = len(PNG_SIGNATURE)
    if raw[offset + 4:offset + _CHUNK_HEADER.size] != b"IHDR":
        return "image_decode_error"
    previous = None
    idat: list[memoryview] = []
    decoded_limit = 0
    while offset < len(raw):
        if len(raw) - offset < _CHUNK_HEADER.size + _CHUNK_CRC.size:
            return "png_truncated_chunk"
        length, kind = _CHUNK_HEADER.unpack_from(raw, offset)
        crc_offset = offset + _CHUNK_HEADER.size + length
        end = crc_offset + _CHUNK_CRC.size
        if length > 0x7FFF_FFFF:
            return "png_invalid_structure"
        if end > len(raw):
            return "png_truncated_chunk"
        expected, = _CHUNK_CRC.unpack_from(raw, crc_offset)
        if crc32(raw[offset + 4:crc_offset]) != expected:
            return "png_crc_mismatch"

        payload_offset = offset + _CHUNK_HEADER.size
        if kind == b"IHDR":
            if previous is not None or length != 13:
                return "png_invalid_structure"
            width, height = _DIMENSIONS.unpack_from(raw, payload_offset)
            if not (0 < width <= 0x7FFF_FFFF and 0 < height <= 0x7FFF_FFFF):
                return "png_invalid_structure"
            if width * height > max_pixels:
                return "decoded_pixel_limit"
            # Bound inflation by 16-bit RGBA and one filter byte per row in each Adam7 pass.
            decoded_limit = 8 * width * height + 7 * height
        if kind == b"IDAT":
            if idat and previous != b"IDAT":
                return "png_invalid_structure"
            idat.append(raw[payload_offset:crc_offset])
        if kind == b"IEND":
            if length or not idat or end != len(raw):
                return "png_invalid_structure"
            # A pixel decoder may finish reading the raster before validating the zlib trailer.
            return None if _complete_image_stream(idat, decoded_limit) else "png_invalid_image_data"
        previous = kind
        offset = end
    return "png_missing_iend"


def jpeg_has_complete_scan(data: bytes) -> bool:
    """Find the end marker of the JPEG codestream, skipping metadata and stuffed bytes."""
    offset = 2  # The caller has recognized SOI.
    in_scan = False
    saw_scan = False
    while offset < len(data):
        if in_scan:
            offset = data.find(b"\xff", offset)
            if offset < 0:
                return False
        elif data[offset] != 0xFF:
            return False

        while offset < len(data) and data[offset] == 0xFF:
            offset += 1  # Marker fill bytes.
        if offset == len(data):
            return False
        marker = data[offset]
        offset += 1
        if marker == 0xD9:  # EOI. A JPEG file may carry data after its codestream.
            return saw_scan
        if marker == 0x01 or (in_scan and (marker == 0 or 0xD0 <= marker <= 0xD7)):
            continue  # TEM, stuffed 0xFF, or restart marker.
        if marker in (0, 0xD8) or 0xD0 <= marker <= 0xD7:
            return False
        if offset + _JPEG_SEGMENT_LENGTH.size > len(data):
            return False
        length, = _JPEG_SEGMENT_LENGTH.unpack_from(data, offset)
        if length < _JPEG_SEGMENT_LENGTH.size or offset + length > len(data):
            return False
        offset += length
        if marker == 0xDA:  # SOS starts entropy-coded bytes, including progressive scans.
            saw_scan = True
            in_scan = True
        elif marker != 0xDC:  # DNL may occur within the first scan.
            in_scan = False
    return False
