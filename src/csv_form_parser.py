"""CSV adapter for the PDF-only Google Form Parser route.

The one-record CSV is rendered to a temporary, searchable PDF for detection.
Detected values are substituted in a copy of the original CSV text cell.
"""

from __future__ import annotations

import csv
import hashlib
import re
from pathlib import Path

import pymupdf

from bfsi_google_sdp.entities import Finding
from bfsi_google_sdp.generators import SyntheticValueGenerator


CSV_HEADERS = ("document_filename", "full_text")


def read_document_csv(path: Path) -> tuple[str, str]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != CSV_HEADERS:
            raise ValueError(f"Expected CSV columns {CSV_HEADERS}: {path}")
        records = list(reader)
    if len(records) != 1:
        raise ValueError(f"Expected one document record in {path}; found {len(records)}")
    filename = records[0]["document_filename"]
    text = records[0]["full_text"]
    expected_filename = f"{path.stem.removesuffix('_scrubbed')}.pdf"
    if filename != expected_filename or not text or not text.strip():
        raise ValueError(f"Invalid document name or empty text in {path}")
    return filename, text


def write_document_csv(path: Path, filename: str, full_text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADERS)
        writer.writerow((filename, full_text))


def render_text_pdf(full_text: str, path: Path) -> None:
    """Preserve original line boundaries without wrapping the study's CSV text."""
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    line_index = 0
    for line in full_text.split("\n"):
        if len(line) > 110:
            raise ValueError("CSV text line is too wide for the fixed PDF rendering")
        if line_index >= 55:
            page = document.new_page(width=612, height=792)
            line_index = 0
        page.insert_text((40, 45 + line_index * 12), line, fontname="cour", fontsize=8)
        line_index += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(path)
    document.close()


def occurrences(text: str, value: str) -> list[tuple[int, int]]:
    """Find source-text spans while tolerating whitespace changes in parser output."""
    words = value.split()
    if not words:
        return []
    pattern = r"\s+".join(re.escape(word) for word in words)
    return [(match.start(), match.end()) for match in re.finditer(pattern, text, re.IGNORECASE)]


def substitute_findings(text: str, findings: list[Finding], seed: str) -> tuple[str, list[dict], list[dict]]:
    generator = SyntheticValueGenerator(seed=seed)
    proposed: dict[tuple[int, int, str], dict] = {}
    unmatched: list[dict] = []
    for finding in findings:
        spans = occurrences(text, finding.text)
        if not spans:
            unmatched.append(finding.as_dict())
            continue
        for start, end in spans:
            key = (start, end, finding.entity_type)
            proposal = {
                "start": start, "end": end, "original": text[start:end],
                "detected_value": finding.text, "detected_type": finding.entity_type,
                "parser_type": finding.info_type, "confidence": finding.score,
                "source": finding.source,
            }
            existing = proposed.get(key)
            if existing is None or (finding.source == "document-parser", finding.score) > (
                existing["source"] == "document-parser", existing["confidence"]
            ):
                proposed[key] = proposal

    chosen: list[dict] = []
    for proposal in sorted(proposed.values(), key=lambda item: (
        -(item["end"] - item["start"]), item["source"] != "document-parser", -item["confidence"]
    )):
        if any(max(proposal["start"], item["start"]) < min(proposal["end"], item["end"]) for item in chosen):
            continue
        replacement = generator.substitute(
            proposal["detected_type"], proposal["original"],
            max_length=len(proposal["original"]),
        )
        if replacement.startswith("<") and replacement.endswith(">"):
            replacement = generator._pattern_preserving_value(
                proposal["original"], len(proposal["original"]),
                generator._rng(proposal["detected_type"], proposal["original"] + "|csv"),
            )
        if replacement.casefold() == proposal["original"].casefold():
            raise ValueError(f"Replacement equals original at offset {proposal['start']}")
        chosen.append({**proposal, "replacement": replacement})

    output = text
    for item in sorted(chosen, key=lambda item: item["start"], reverse=True):
        output = output[:item["start"]] + item["replacement"] + output[item["end"]:]
    return output, sorted(chosen, key=lambda item: item["start"]), unmatched


def document_seed(filename: str) -> str:
    return hashlib.sha256(f"document-parser-csv|{filename}".encode()).hexdigest()
