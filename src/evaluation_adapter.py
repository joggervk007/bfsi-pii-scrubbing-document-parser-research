"""Translate Google Form Parser entities into the shared PDF evaluation schema."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from bfsi_google_sdp.entities import Finding
from bfsi_google_sdp.exact_matches import expand_exact_matches
from bfsi_google_sdp.extractors import extract_pdf_pages

from src.entity_detector import extract_entities_from_google_form_json


TYPE_MAP = {
    "person": "PERSON",
    "organization": "ORGANIZATION",
    "email": "EMAIL_ADDRESS",
    "url": "URL",
    "phone": "PHONE_NUMBER",
    "address": "ADDRESS",
    "date_time": "DATE_TIME",
}
SSN_RE = re.compile(r"(?<!\d)\d{3}[- ]?\d{2}[- ]?\d{4}(?!\d)")
CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def _entity_type(parser_type: str, value: str) -> str:
    if parser_type != "id":
        return TYPE_MAP.get(parser_type, parser_type.upper())
    if SSN_RE.search(value):
        return "SSN"
    if CARD_RE.search(value):
        return "CREDIT_CARD"
    return "ID"


def findings_from_parser_json(
    source_pdf: Path,
    raw_json: Path,
    entities_json: Path,
) -> list[Finding]:
    """Retain Form Parser detections and add separately labeled exact repeats."""
    extract_entities_from_google_form_json(str(raw_json), str(entities_json))
    entities = json.loads(entities_json.read_text(encoding="utf-8"))
    pages = extract_pdf_pages(source_pdf)
    findings: list[Finding] = []
    used_offsets: dict[tuple[int, str, str], set[int]] = defaultdict(set)
    seen: set[tuple[int, str, str, int | None]] = set()
    for entity in entities:
        page_number = int(entity.get("page_index", 0)) + 1
        if page_number < 1 or page_number > len(pages):
            continue
        value = str(entity.get("text") or "").strip()
        if not value:
            continue
        parser_type = str(entity.get("type") or "").lower()
        entity_type = _entity_type(parser_type, value)
        offsets = [match.start() for match in re.finditer(re.escape(value), pages[page_number - 1])]
        used = used_offsets[(page_number, entity_type, value)]
        start = next((offset for offset in offsets if offset not in used), None)
        if start is not None:
            used.add(start)
        key = (page_number, entity_type, value, start)
        if key in seen:
            continue
        seen.add(key)
        score = entity.get("confidence")
        findings.append(Finding(
            entity_type=entity_type,
            info_type=parser_type,
            text=value,
            page_number=page_number,
            start=start,
            end=start + len(value) if start is not None else None,
            likelihood="Not applicable",
            score=float(score) if score is not None else 0.0,
            source="document-parser",
        ))
    return expand_exact_matches(findings, pages)
