#!/usr/bin/env python3
"""Recompress embedded RGB/gray PDF images without rasterizing PDF pages.

Usage: python compress_pdf_images.py input.pdf output.pdf --quality 92

Page content streams, geometry, navigation and annotations are cloned unchanged.
Existing JPEG/JPX images are kept to avoid generational image loss.  Images with
masks, nontrivial Decode arrays, other color spaces, or !=8 bits are also kept.
All image pixel dimensions are preserved; this program never downsamples.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from typing import Any

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, NumberObject


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def outline_signature(reader: PdfReader) -> list[dict[str, Any]]:
    def branch(items: list) -> list[dict[str, Any]]:
        result = []
        for entry in items:
            if isinstance(entry, list):
                result.append({"children": branch(entry)})
            else:
                result.append({
                    "title": str(entry.title),
                    "page": reader.get_destination_page_number(entry),
                    "type": str(entry.get("/Type")),
                })
        return result
    return branch(reader.outline)


def page_signature(reader: PdfReader) -> list[dict[str, Any]]:
    out = []
    for page in reader.pages:
        content = page.get_contents()
        out.append({
            "mediabox": [float(x) for x in page.mediabox],
            "cropbox": [float(x) for x in page.cropbox],
            "trimbox": [float(x) for x in page.trimbox],
            "bleedbox": [float(x) for x in page.bleedbox],
            "artbox": [float(x) for x in page.artbox],
            "rotation": page.rotation,
            "content_sha256": sha256(content.get_data() if content else b"").hexdigest(),
            "annotation_count": len(page.get("/Annots", [])),
        })
    return out


def image_signature(reader: PdfReader) -> list[list[list[Any]]]:
    result = []
    for page in reader.pages:
        images = []
        seen: set[int] = set()

        def collect(resources):
            if not resources:
                return
            resources = resources.get_object() if hasattr(resources, "get_object") else resources
            xobjects = resources.get("/XObject", {})
            xobjects = xobjects.get_object() if hasattr(xobjects, "get_object") else xobjects
            for name, ref in xobjects.items():
                obj = ref.get_object()
                identity = id(obj)
                if identity in seen:
                    continue
                seen.add(identity)
                if obj.get("/Subtype") == "/Image":
                    images.append([str(name), int(obj["/Width"]), int(obj["/Height"])])
                elif obj.get("/Subtype") == "/Form":
                    collect(obj.get("/Resources", {}))

        collect(page.get("/Resources", {}))
        result.append(images)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--quality", type=int, default=92)
    ap.add_argument("--minimum-saving", type=float, default=0.05,
                    help="Leave an image untouched unless JPEG saves this fraction")
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()
    source, target = args.input.resolve(), args.output.resolve()
    if source == target:
        raise SystemExit("Input and output must differ; original PDFs are never overwritten.")
    if target.exists():
        raise SystemExit(f"Output already exists; use a new path: {target}")
    if not 80 <= args.quality <= 100:
        raise SystemExit("Use a high JPEG quality between 80 and 100.")
    if not 0 <= args.minimum_saving < 1:
        raise SystemExit("minimum-saving must be between 0 (inclusive) and 1 (exclusive).")
    report_path = (args.report or target.with_suffix(".compression.json")).resolve()
    if report_path in (source, target):
        raise SystemExit("Report must not overwrite the input or output PDF.")
    if report_path.exists():
        raise SystemExit(f"Report already exists; use a new path: {report_path}")
    initial_hash = digest(source)
    original = PdfReader(source)
    if original.is_encrypted:
        raise SystemExit("Encrypted PDF is not supported.")
    if original.get_fields():
        raise SystemExit("Fillable PDF needs separate field verification; refusing generic compression.")
    writer = PdfWriter()
    writer.clone_document_from_reader(original)
    seen: set[int] = set()
    log = []

    def visit(resources, page_number: int):
        if not resources:
            return
        resources = resources.get_object() if hasattr(resources, "get_object") else resources
        xobjects = resources.get("/XObject", {})
        xobjects = xobjects.get_object() if hasattr(xobjects, "get_object") else xobjects
        for name, reference in xobjects.items():
            obj = reference.get_object()
            identity = id(obj)
            if identity in seen:
                continue
            seen.add(identity)
            if obj.get("/Subtype") == "/Form":
                visit(obj.get("/Resources", {}), page_number)
                continue
            if obj.get("/Subtype") != "/Image":
                continue
            width, height = int(obj["/Width"]), int(obj["/Height"])
            filters = obj.get("/Filter", [])
            filters = [str(f) for f in filters] if isinstance(filters, list) else [str(filters)]
            entry = {
                "first_page": page_number, "resource": str(name),
                "width": width, "height": height, "filter_before": filters,
                "bytes_before": len(obj._data), "status": "kept",
            }
            log.append(entry)
            if "/DCTDecode" in filters or "/JPXDecode" in filters:
                entry["reason"] = "preserve_existing_lossy_image"
                continue
            if obj.get("/SMask") or obj.get("/Mask") or obj.get("/ImageMask"):
                entry["reason"] = "mask_or_transparency"
                continue
            if int(obj.get("/BitsPerComponent", 0)) != 8:
                entry["reason"] = "not_8_bit"
                continue
            colorspace = str(obj.get("/ColorSpace"))
            mode = {"/DeviceRGB": "RGB", "/DeviceGray": "L"}.get(colorspace)
            if mode is None:
                entry["reason"] = "non_device_RGB_or_gray_colorspace"
                continue
            decode = obj.get("/Decode")
            expected = [0, 1] * (3 if mode == "RGB" else 1)
            if decode is not None and list(decode) != expected:
                entry["reason"] = "nonstandard_decode_array"
                continue
            raw = obj.get_data()
            expected_length = width * height * (3 if mode == "RGB" else 1)
            if len(raw) != expected_length:
                entry["reason"] = "decoded_byte_length_not_raw_pixels"
                continue
            image = Image.frombytes(mode, (width, height), raw)
            stream = BytesIO()
            image.save(stream, format="JPEG", quality=args.quality,
                       optimize=True, progressive=False, subsampling=0)
            encoded = stream.getvalue()
            if len(encoded) >= len(obj._data) * (1 - args.minimum_saving):
                entry["reason"] = "insufficient_saving"
                continue
            # Change only the image codec, keeping its pixel dimensions and placement.
            obj._data = encoded
            if hasattr(obj, "decoded_self"):
                obj.decoded_self = None
            obj[NameObject("/Filter")] = NameObject("/DCTDecode")
            obj[NameObject("/BitsPerComponent")] = NumberObject(8)
            obj[NameObject("/ColorSpace")] = NameObject(colorspace)
            obj.pop(NameObject("/DecodeParms"), None)
            obj.pop(NameObject("/Decode"), None)
            entry.update(status="recompressed", quality=args.quality,
                         jpeg_subsampling="4:4:4", bytes_after=len(encoded))

    for number, page in enumerate(writer.pages, 1):
        visit(page.get("/Resources", {}), number)
    # Validate a complete in-memory candidate before creating deliverables.
    candidate = BytesIO()
    writer.write(candidate)
    candidate.seek(0)
    result = PdfReader(candidate)
    assertions = {
        "original_file_unchanged": digest(source) == initial_hash,
        "all_page_geometry_content_and_annotations_preserved": page_signature(original) == page_signature(result),
        "bookmarks_preserved": outline_signature(original) == outline_signature(result),
        "image_pixel_dimensions_and_page_association_preserved": image_signature(original) == image_signature(result),
        "metadata_preserved": dict(original.metadata or {}) == dict(result.metadata or {}),
        "page_count_preserved": len(original.pages) == len(result.pages),
    }
    if not all(assertions.values()):
        raise RuntimeError(f"Structural verification failed: {assertions}")
    encoded = candidate.getvalue()
    before, after = source.stat().st_size, len(encoded)
    report = {
        "input": str(source), "output": str(target),
        "bytes_before": before, "bytes_after": after,
        "MB_before_decimal": before / 1e6, "MB_after_decimal": after / 1e6,
        "reduction_percent": 100 * (1 - after / before),
        "quality": args.quality, "downsampled": False,
        "method": "Image XObject JPEG recompression, 4:4:4; original JPEG retained; PDF pages not rasterized",
        "page_count": len(result.pages), "bookmarks": outline_signature(result),
        "assertions": assertions, "images": log,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    created_target = False
    created_report = False
    try:
        with report_path.open("x", encoding="utf-8") as report_stream:
            created_report = True
            with target.open("xb") as target_stream:
                created_target = True
                target_stream.write(encoded)
            json.dump(report, report_stream, ensure_ascii=False, indent=2)
            report_stream.write("\n")
    except Exception:
        if created_target:
            target.unlink(missing_ok=True)
        if created_report:
            report_path.unlink(missing_ok=True)
        raise
    print(json.dumps({k: v for k, v in report.items() if k != "images"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
