"""PDF handling. A PDF with a text layer is read for free; a scan is rendered to page images."""
import pymupdf

MAX_PAGES = 4


def pdf_to_text_or_images(data: bytes) -> tuple[str, list[bytes]]:
    """Return (text, []) when the PDF has a text layer, else ("", [png per page])."""
    doc = pymupdf.open(stream=data, filetype="pdf")
    text = "\n".join(page.get_text() for page in doc).strip()
    if len(text) >= 40 * max(1, len(doc)):
        return text, []
    images = [doc[i].get_pixmap(dpi=110, colorspace=pymupdf.csGRAY).tobytes("png") for i in range(min(len(doc), MAX_PAGES))]
    return "", images
