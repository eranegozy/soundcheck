"""QR sticker helpers for admin print page."""

import re

import segno


def qr_svg_for_url(url: str) -> str:
    # segno emits width/height but no viewBox; without viewBox the paths stay
    # at that pixel size and will not scale with CSS.
    svg = segno.make(url, error="m").svg_inline(border=0, scale=1)
    width_match = re.search(r'\swidth="(\d+(?:\.\d+)?)"', svg)
    height_match = re.search(r'\sheight="(\d+(?:\.\d+)?)"', svg)
    if not width_match or not height_match:
        raise ValueError("QR SVG missing width/height")
    width, height = width_match.group(1), height_match.group(1)
    return re.sub(
        r"<svg\b[^>]*>",
        (
            f'<svg class="sticker-qr-svg" viewBox="0 0 {width} {height}" '
            f'width="100%" height="100%" '
            f'preserveAspectRatio="xMidYMid meet">'
        ),
        svg,
        count=1,
    )


def sticker_payload(item: dict, detail_url: str) -> dict:
    components = item.get("components") or []
    return {
        "item_id": item["item_id"],
        "display_name": item["display_name"],
        "location": item["location_label"],
        "components": components,
        "components_text": "; ".join(components) if components else "—",
        "detail_url": detail_url,
        "qr_svg": qr_svg_for_url(detail_url),
    }
