#!/usr/bin/env python3
"""Package existing handwritten images/PDF pages, without generating or compressing.

Dependencies: Pillow, reportlab, pypdf.

Manifest example (all relative paths resolve beside the manifest):
  {"body": {"images": ["pages/01.png", "pages/02.png", "pages/03.png"]},
   "layout": "A3-2up", "appendices": [{"pdf": "records.pdf", "pages": [2],
   "label": "Original record"}], "output": "report.pdf", "title": "Report"}

Alternatively use "body": {"pdf": "body.pdf", "pages": [3, 1, 2]}.
Page selections are ordered, 1-based lists; omission selects every PDF page.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from typing import Any

from PIL import Image
from pypdf import PageObject, PdfReader, PdfWriter, Transformation
from pypdf.errors import PyPdfError
from pypdf.generic import RectangleObject
from reportlab.lib.pagesizes import A3, A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def resolve_path(base: Path, value: Any, context: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{context} must be a nonempty path string")
    path = Path(value).expanduser()
    return (base / path).resolve() if not path.is_absolute() else path.resolve()


def select_pages(reader: PdfReader, selection: Any, context: str) -> list[int]:
    if selection is None:
        result = list(range(len(reader.pages)))
    else:
        if not isinstance(selection, list) or not selection:
            raise ValueError(f"{context}.pages must be a nonempty 1-based list")
        if any(type(n) is not int or n < 1 or n > len(reader.pages) for n in selection):
            raise ValueError(f"{context}.pages contains a noninteger or out-of-range page")
        result = [n - 1 for n in selection]
    if not result:
        raise ValueError(f"{context} contains no pages")
    return result


def pixel_signature(image: Image.Image) -> tuple[int, int, str]:
    """Canonical decoded pixel hash, including alpha, never just encoded bytes."""
    rgba = image.convert("RGBA")
    return image.width, image.height, sha256(rgba.tobytes()).hexdigest()


def page_image_hashes(page: PageObject) -> set[tuple[int, int, str]]:
    # PDF resources may reuse one image in multiple positions. A set deliberately
    # permits that lossless deduplication, while checking every embedded image.
    result = set()
    for image in page.images:
        if image.image is None:
            raise ValueError(f"Cannot decode embedded image for verification: {image.name}")
        result.add(pixel_signature(image.image))
    return result


def geometry(page: PageObject) -> dict[str, Any]:
    return {key: [float(v) for v in getattr(page, key)]
            for key in ("mediabox", "cropbox", "trimbox", "bleedbox", "artbox")} | {
                "rotation": page.rotation,
            }


def content_hash(page: PageObject) -> str:
    content = page.get_contents()
    return sha256(content.get_data() if content else b"").hexdigest()


def bookmark_signature(reader: PdfReader) -> list[dict[str, Any]]:
    """Resolve navigation targets, rejecting dangling or malformed destinations."""
    result = []

    def visit(entries):
        for entry in entries:
            if isinstance(entry, list):
                visit(entry)
                continue
            page_number = reader.get_destination_page_number(entry)
            if page_number is None or not 0 <= page_number < len(reader.pages):
                raise RuntimeError(f"Invalid bookmark destination: {entry.title}")
            result.append({"title": str(entry.title), "page": page_number})

    visit(reader.outline)
    return result


def image_body_pdf(paths: list[Path]) -> tuple[PdfReader, list[set]]:
    """Embed original pixels losslessly on A4; no resize or JPEG conversion."""
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4, invariant=1, pageCompression=1)
    expected = []
    width, height = A4
    for path in paths:
        with Image.open(path) as image:
            if image.mode not in {"1", "L", "LA", "P", "RGB", "RGBA"}:
                raise ValueError(f"Unsupported image mode {image.mode}: {path}; use 8-bit RGB/RGBA/gray")
            expected.append({pixel_signature(image)})
            scale = min(width / image.width, height / image.height)
            draw_width, draw_height = image.width * scale, image.height * scale
            pdf.drawImage(ImageReader(image), (width - draw_width) / 2,
                          (height - draw_height) / 2, width=draw_width,
                          height=draw_height, mask="auto")
            pdf.showPage()
    pdf.save()
    buffer.seek(0)
    reader = PdfReader(buffer)
    for page, hashes in zip(reader.pages, expected):
        if page_image_hashes(page) != hashes:
            raise ValueError("Image embedding changed decoded pixels; no output was written")
    return reader, expected


def place_page(destination: PageObject, original: PageObject,
               x: float, y: float, width: float, height: float) -> dict[str, float]:
    """Fit the visible crop rectangle; normalize rotation on a private copy."""
    holder = PdfWriter()
    source = holder.add_page(original)
    # Access these before rotation, so inherited boxes become explicit copies.
    source.mediabox = RectangleObject(list(source.mediabox))
    source.cropbox = RectangleObject(list(source.cropbox))
    if source.rotation:
        source.transfer_rotation_to_content()
    crop = source.cropbox
    sw, sh = float(crop.width), float(crop.height)
    if sw <= 0 or sh <= 0:
        raise ValueError("A body PDF page has an empty CropBox")
    scale = min(width / sw, height / sh)
    tx = x + (width - sw * scale) / 2
    ty = y + (height - sh * scale) / 2
    transform = (Transformation().translate(-float(crop.left), -float(crop.bottom))
                 .scale(scale).translate(tx, ty))
    destination.merge_transformed_page(source, transform, expand=False)
    return {"x": tx, "y": ty, "width": sw * scale, "height": sh * scale}


def package(manifest_path: Path, report_argument: str | None = None) -> dict[str, Any]:
    manifest_path = manifest_path.resolve()
    base = manifest_path.parent
    spec = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        raise ValueError("The manifest must be a JSON object")
    layout = spec.get("layout", "A4")
    if not isinstance(layout, str) or layout not in {"A4", "A3-2up"}:
        raise ValueError("layout must be A4 or A3-2up")
    output = resolve_path(base, spec.get("output"), "output")
    report_path = (resolve_path(base, report_argument, "--report") if report_argument
                   else output.with_suffix(".json"))
    if output == report_path or output == manifest_path or report_path == manifest_path:
        raise ValueError("Output, report and manifest paths must differ; use --report if necessary")
    if output.exists() or report_path.exists():
        raise FileExistsError("Refusing to overwrite an existing output or report")
    body_spec = spec.get("body")
    if isinstance(body_spec, list):
        body_spec = {"images": body_spec}
    if not isinstance(body_spec, dict) or (("images" in body_spec) == ("pdf" in body_spec)):
        raise ValueError("body must specify exactly one of images or pdf")
    readers: list[PdfReader] = []
    input_paths: set[Path] = {manifest_path}

    def open_pdf(value: Any, context: str) -> tuple[Path, PdfReader]:
        path = resolve_path(base, value, context)
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError(f"Encrypted input is unsupported: {path.name}")
        readers.append(reader)
        input_paths.add(path)
        return path, reader

    if "images" in body_spec:
        if "pages" in body_spec:
            raise ValueError("body.pages is only valid with body.pdf")
        images = body_spec["images"]
        if not isinstance(images, list) or not images:
            raise ValueError("body.images must be a nonempty path list")
        paths = [resolve_path(base, name, "body.images") for name in images]
        input_paths.update(paths)
        body_reader, body_hashes = image_body_pdf(paths)
        readers.append(body_reader)
        body_pages = list(body_reader.pages)
        body_labels = [{"image": str(path.relative_to(base)) if path.is_relative_to(base)
                        else str(path)} for path in paths]
    else:
        path, body_reader = open_pdf(body_spec["pdf"], "body.pdf")
        indices = select_pages(body_reader, body_spec.get("pages"), "body")
        body_pages = [body_reader.pages[i] for i in indices]
        body_hashes = [page_image_hashes(page) for page in body_pages]
        body_labels = [{"pdf": str(path), "page": i + 1} for i in indices]

    appendix_spec = spec.get("appendices", [])
    if not isinstance(appendix_spec, list):
        raise ValueError("appendices must be an ordered list")
    appendices = []
    for number, appendix in enumerate(appendix_spec, 1):
        if not isinstance(appendix, dict) or "pdf" not in appendix:
            raise ValueError(f"appendices[{number}] must contain pdf")
        path, reader = open_pdf(appendix["pdf"], f"appendices[{number}].pdf")
        indices = select_pages(reader, appendix.get("pages"), f"appendices[{number}]")
        label = appendix.get("label")
        if label is not None and (not isinstance(label, str) or not label.strip()):
            raise ValueError("Appendix labels must be nonempty strings")
        appendices.append((path, reader, indices, label))
    if output in input_paths or report_path in input_paths:
        raise ValueError("Output and report must not be any input file")
    input_hashes = {str(path): sha256(path.read_bytes()).hexdigest() for path in input_paths}
    writer = PdfWriter()
    page_map: list[dict[str, Any]] = []
    expected_hashes: list[set] = []
    appendix_checks = []
    expected_bookmarks: list[dict[str, Any]] = []
    paper_width, paper_height = A4 if layout == "A4" else landscape(A3)
    slots = 1 if layout == "A4" else 2
    slot_width = paper_width / slots
    for start in range(0, len(body_pages), slots):
        spread = PageObject.create_blank_page(width=paper_width, height=paper_height)
        group = []
        hashes = set()
        for slot, index in enumerate(range(start, min(start + slots, len(body_pages)))):
            rectangle = place_page(spread, body_pages[index], slot * slot_width,
                                   0, slot_width, paper_height)
            hashes.update(body_hashes[index])
            group.append({"body_page": index + 1, **body_labels[index],
                          "slot": "left" if slots == 2 and slot == 0 else
                                  "right" if slots == 2 else "full", "rectangle": rectangle})
        writer.add_page(spread)
        expected_hashes.append(hashes)
        page_map.append({"kind": "body", "layout": layout, "sources": group,
                         "blank_right_half": slots == 2 and len(group) == 1})
    body_output_pages = len(writer.pages)
    for path, reader, indices, label in appendices:
        appendix_start = len(writer.pages)
        for index in indices:
            original = reader.pages[index]
            output_index = len(writer.pages)
            writer.add_page(original)
            expected_hashes.append(page_image_hashes(original))
            appendix_checks.append((output_index, geometry(original), content_hash(original),
                                    len(original.get("/Annots", []))))
            page_map.append({"kind": "appendix", "pdf": str(path),
                             "source_page": index + 1, "label": label})
        if label:
            # The destination must already exist. Otherwise pypdf can store a
            # bare integer instead of a page reference, breaking navigation.
            writer.add_outline_item(label, appendix_start)
            expected_bookmarks.append({"title": label, "page": appendix_start})
    metadata = spec.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be an object")
    title = spec.get("title", metadata.get("title"))
    if title is not None:
        if not isinstance(title, str):
            raise ValueError("title must be a string")
        writer.add_metadata({"/Title": title})
    encoded = BytesIO()
    writer.write(encoded)
    encoded.seek(0)
    result = PdfReader(encoded)
    expected_count = body_output_pages + sum(len(indices) for _, _, indices, _ in appendices)
    if len(result.pages) != expected_count:
        raise RuntimeError("Total page count verification failed")
    actual_bookmarks = bookmark_signature(result)
    if actual_bookmarks != expected_bookmarks:
        raise RuntimeError("Bookmark title or target page verification failed")
    for index in range(body_output_pages):
        page = result.pages[index]
        if (abs(float(page.mediabox.width) - paper_width) > 0.01 or
                abs(float(page.mediabox.height) - paper_height) > 0.01 or page.rotation != 0):
            raise RuntimeError("Body paper size verification failed")
    for index, source_geometry, source_contents, annotation_count in appendix_checks:
        page = result.pages[index]
        if (geometry(page) != source_geometry or content_hash(page) != source_contents or
                len(page.get("/Annots", [])) != annotation_count):
            raise RuntimeError("An appendix original page was altered")
    for index, (page, hashes) in enumerate(zip(result.pages, expected_hashes), 1):
        if page_image_hashes(page) != hashes:
            raise RuntimeError(f"Embedded image pixel hash mismatch on output page {index}")
    if any(sha256(Path(path).read_bytes()).hexdigest() != checksum
           for path, checksum in input_hashes.items()):
        raise RuntimeError("An input changed during packaging")
    report = {
        "output": str(output), "layout": layout, "body_source_pages": len(body_pages),
        "body_output_pages": body_output_pages,
        "appendix_pages": len(result.pages) - body_output_pages,
        "total_pages": len(result.pages), "page_map": page_map,
        "bookmarks": actual_bookmarks,
        "validation": {"page_count": True, "body_A4_or_A3_size": True,
                       "appendix_original_geometry_content_annotation_count": True,
                       "all_embedded_image_pixels": True, "inputs_unchanged": True,
                       "created_bookmark_titles_and_targets": True},
        "image_hashes_by_output_page": [sorted(hashes) for hashes in expected_hashes],
        "output_sha256": sha256(encoded.getvalue()).hexdigest(),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation protects originals even if another process wrote the path.
    # Reserve report first so a pre-existing report cannot leave an orphan PDF.
    created_report = False
    created_output = False
    try:
        with report_path.open("x", encoding="utf-8") as report_stream:
            created_report = True
            with output.open("xb") as output_stream:
                created_output = True
                output_stream.write(encoded.getvalue())
            json.dump(report, report_stream, ensure_ascii=False, indent=2)
            report_stream.write("\n")
    except Exception:
        # Close handles before unlinking, including on Windows.
        if created_output:
            output.unlink(missing_ok=True)
        if created_report:
            report_path.unlink(missing_ok=True)
        raise
    return report | {"report": str(report_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--report", help="Report path, also relative to the manifest directory")
    args = parser.parse_args()
    try:
        result = package(args.manifest, args.report)
    except (OSError, ValueError, RuntimeError, KeyError, PyPdfError) as error:
        parser.exit(1, f"package_pdf: {error}\n")
    print(json.dumps({key: result[key] for key in
                     ("output", "report", "layout", "body_output_pages", "appendix_pages", "total_pages")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
