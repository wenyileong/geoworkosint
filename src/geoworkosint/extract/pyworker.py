"""Out-of-process parsers for libraries that run in Python (pikepdf, c2pa, Pillow).

Run as ``python -I pyworker.py <kind> <path>``; prints one JSON document. ``redact_image`` reads the boxes
from ``boxes.json`` beside the working copy and returns the redacted picture as PNG (base64).
Parsing hostile files in a separate process keeps a crash or exploit away from
the application. The PDF is opened read-only and never saved.
"""

import json
import sys


def pdf(path):
    import pikepdf

    with pikepdf.open(path) as doc:
        docinfo = {str(k): str(v) for k, v in doc.docinfo.items()}
        meta = doc.Root.get("/Metadata")
        xmp = bytes(meta.read_bytes()).decode("utf-8", "replace") if meta is not None else None
        return {"docinfo": docinfo, "xmp": xmp, "pdf_version": str(doc.pdf_version),
                "pages": len(doc.pages), "encrypted": bool(doc.is_encrypted)}


def c2pa_manifest(path):
    import c2pa

    try:
        reader = c2pa.Reader(path)
    except Exception as exc:  # no manifest, or unsupported format
        name = type(exc).__name__
        if "NotFound" in name or "NotFound" in str(exc) or "no JUMBF" in str(exc):
            return {"present": False}
        if "NotSupported" in name or "not supported" in str(exc).lower():
            return {"present": False, "unsupported": True}
        raise
    try:
        store = json.loads(reader.json())
        state = reader.get_validation_state()
        return {"present": True, "validation_state": str(state) if state is not None else None, "store": store}
    finally:
        reader.close()


def redact_image(path):
    """Fill each box (left, top, right, bottom in pixels) with black; return PNG bytes, metadata dropped."""
    import base64
    import io
    import os
    from PIL import Image, ImageDraw
    Image.MAX_IMAGE_PIXELS = 200_000_000
    with open(os.path.join(os.path.dirname(path), "boxes.json"), encoding="utf-8") as fh:
        boxes = json.load(fh)
    with Image.open(path) as im:
        im.load()
        out = im.convert("RGB")
    draw = ImageDraw.Draw(out)
    for left, top, right, bottom in boxes:
        draw.rectangle([int(left), int(top), int(right) - 1, int(bottom) - 1], fill=(0, 0, 0))
    buf = io.BytesIO()
    out.save(buf, format="PNG")             # a new file: no EXIF, XMP or other metadata from the original
    return {"width": out.width, "height": out.height, "png_b64": base64.b64encode(buf.getvalue()).decode("ascii")}


if __name__ == "__main__":
    kind, path = sys.argv[1], sys.argv[2]
    result = {"pdf": pdf, "c2pa": c2pa_manifest, "redact_image": redact_image}[kind](path)
    # Bytes, not text: on Windows the text stream uses the console code page (see geodata/worker.py).
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=True, sort_keys=True).encode("ascii"))
