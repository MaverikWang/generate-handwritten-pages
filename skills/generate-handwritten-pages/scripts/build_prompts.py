#!/usr/bin/env python3
"""Build one exact-content prompt per sheet; does not call an image API."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def existing_file(base: Path, value: object, field: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{field} must name a local file')
    path = (base / value).resolve()
    if not path.is_file():
        raise ValueError(f'{field} file does not exist: {path}')
    return path


def build(job_path: Path) -> list[dict]:
    job_path = job_path.resolve()
    job = json.loads(job_path.read_text(encoding='utf-8'))
    if not isinstance(job, dict):
        raise ValueError('job must be a JSON object')
    limit = job.get('max_pages')
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError('max_pages must be a positive integer')
    pages = job.get('pages')
    if not isinstance(pages, list) or not pages:
        raise ValueError('pages must be a nonempty list')
    if len(pages) > limit:
        raise ValueError(f'{len(pages)} generated pages exceeds max_pages={limit}')
    refs = job.get('style_references')
    if not isinstance(refs, list) or not refs:
        raise ValueError('style_references must contain at least one original handwriting image')
    base = job_path.parent
    reference_paths = [str(existing_file(base, item, 'style_references')) for item in refs]
    image_suffixes = {'.png', '.jpg', '.jpeg', '.webp'}
    if any(Path(path).suffix.lower() not in image_suffixes for path in reference_paths):
        raise ValueError('Style references must be PNG, JPEG or WebP images; render PDF pages first')
    if len(set(reference_paths)) != len(reference_paths):
        raise ValueError('Duplicate style reference paths; use the intended distinct original samples')
    notes = job.get('style_notes', '')
    paper = job.get('paper_notes', 'Plain unruled white A4 paper, black pen.')
    numbered = job.get('page_numbers', False)
    if not isinstance(notes, str) or not isinstance(paper, str) or not isinstance(numbered, bool):
        raise ValueError('style_notes/paper_notes must be strings; page_numbers must be boolean')

    plans = []
    for index, page in enumerate(pages, 1):
        if not isinstance(page, dict):
            raise ValueError(f'page {index} must be an object')
        content_path = existing_file(base, page.get('content_file'), f'page {index} content_file')
        content = content_path.read_text(encoding='utf-8')
        if not content.strip():
            raise ValueError(f'page {index} has empty content')
        checks = page.get('checks', [])
        if not isinstance(checks, list) or any(not isinstance(check, str) for check in checks):
            raise ValueError(f'page {index} checks must be a list of strings')
        folio = (f'Add only the requested small footer page number {index}.' if numbered else
                 'Do not add a page number unless one is explicitly part of the exact content below.')
        prompt = f'''Use case: scientific-educational, reference handwriting style transfer.
Asset: exactly ONE complete portrait A4 sheet (width:height 210:297), realistic flat scan, high resolution.

INPUT ROLES: Images 1 through {len(reference_paths)} are ORIGINAL samples of the same writer's handwriting. They supply STYLE ONLY. The exact content transcription below supplies ALL words, numbers, labels and formulas. Do not copy names, identities, exercise answers, data, grading or page furniture from the style images. There is no printed layout image in this request.

HANDWRITING: Match the specific visible character forms, numerals, letters, mathematical symbols, pen pressure, joins and baseline rhythm of these original samples as closely as possible. Avoid replacing their individual shapes with a generic neat handwriting font, typeset glyphs or uniform repeated characters. Preserve legibility rather than introducing arbitrary noise or extra wobble.
Observed reference-specific features: {notes or 'Use the actual features visible in the supplied original samples; do not invent a different hand.'}

PAPER AND INK: {paper}
Show the whole A4 sheet with natural margins; do not crop words, tables or equations. No hand, desk, pen or unrelated shadows. Do not inherit logos, stamps, grading, signatures or personal information from style samples; preserve any explicitly requested content. {folio}
Use natural handwritten prose and freehand mathematics consistent with the reference. Sparse pages may leave blank space; do not inflate letters to fill the page. Dense pages may tighten line spacing moderately without losing mathematical structure.

CONTENT INVARIANTS: Render EVERY word, condition, heading, table cell, digit, sign, unit and mathematical expression in the transcription, in order. Change only handwritten line breaks. Do not summarize, solve again, correct, add or omit content. Do not add a new title or commentary. TeX is a content specification, not literal text to copy: render its intended fractions, roots, brackets, subscripts, superscripts and symbols; do not write layout commands or markup. Keep complete root scopes, fraction denominators, mean bars, absolute-value signs and parentheses clear.

INTERNAL SHEET {index} OF {len(pages)} (instruction only; do not write this label).

EXACT CONTENT TRANSCRIPTION:

{content}
'''
        if checks:
            prompt += '\nACCURACY GUARDS (instructions only; do not copy onto the paper):\n'
            prompt += '\n'.join(f'- {check}' for check in checks) + '\n'
        plans.append({'page': index, 'content_file': str(content_path), 'prompt': prompt,
                      'referenced_image_paths': list(reference_paths),
                      'transparent_background': False})
    return plans


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        plans = build(args.job)
        output = args.output.resolve()
        if output.exists():
            raise ValueError(f'Output already exists; select a new path: {output}')
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(plans, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except (ValueError, OSError) as error:
        parser.exit(2, f'{error}\n')
    print(json.dumps({'pages': len(plans), 'output': str(output),
                      'image_generation_invoked': False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
