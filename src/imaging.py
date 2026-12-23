"""In-place image downscaling and recompression for Drive -> GCS sync."""

import io
import mimetypes

from PIL import Image, ImageOps, UnidentifiedImageError

# Longest edge (in pixels) an image is allowed to keep. Larger images are
# scaled down proportionally; smaller images keep their dimensions.
MAX_DIM = 1600

# JPEG re-encode quality (0-95 useful range).
JPEG_QUALITY = 80

# Bump this whenever the optimization pipeline changes so already-synced
# images get reprocessed on the next refresh even if their source is unchanged.
PROCESSOR_VERSION = "resize1600-q80-v1"

# PIL format name -> settings we know how to re-encode losslessly enough to
# keep the original file extension (so Sheet image references stay valid).
_JPEG_FORMATS = {"JPEG", "MPO"}
_PNG_FORMATS = {"PNG"}


def optimize_image(data: bytes, filename: str) -> tuple[bytes, str]:
    """Return (optimized_bytes, content_type) for the given image data.

    Downscales so the longest edge is at most ``MAX_DIM`` and recompresses in
    place, keeping the original format/extension. Falls back to the original
    bytes if the image cannot be decoded or optimization does not shrink it.
    """
    try:
        with Image.open(io.BytesIO(data)) as image:
            source_format = (image.format or "").upper()
            if source_format in _JPEG_FORMATS:
                out_format, content_type = "JPEG", "image/jpeg"
            elif source_format in _PNG_FORMATS:
                out_format, content_type = "PNG", "image/png"
            else:
                # Unknown/animated (e.g. GIF, WebP, SVG) - leave untouched.
                return data, _guess_content_type(image, data)

            oriented = ImageOps.exif_transpose(image)
            oriented.thumbnail((MAX_DIM, MAX_DIM), Image.LANCZOS)
            optimized = _encode(oriented, out_format)
    except (UnidentifiedImageError, OSError, ValueError):
        # Not a decodable raster (e.g. SVG) - upload untouched, but keep a
        # correct content type based on the filename where possible.
        guessed, _ = mimetypes.guess_type(filename)
        return data, guessed or "application/octet-stream"

    if len(optimized) < len(data):
        return optimized, content_type
    return data, content_type


def _encode(image: Image.Image, out_format: str) -> bytes:
    buffer = io.BytesIO()
    if out_format == "JPEG":
        rgb = image.convert("RGB") if image.mode not in ("RGB", "L") else image
        rgb.save(
            buffer,
            format="JPEG",
            quality=JPEG_QUALITY,
            optimize=True,
            progressive=True,
        )
    else:
        image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _guess_content_type(image: Image.Image, data: bytes) -> str:
    fmt = (image.format or "").upper()
    mapping = {
        "GIF": "image/gif",
        "WEBP": "image/webp",
        "BMP": "image/bmp",
        "TIFF": "image/tiff",
    }
    return mapping.get(fmt, "application/octet-stream")
