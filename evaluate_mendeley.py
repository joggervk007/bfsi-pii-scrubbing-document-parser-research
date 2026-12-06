"""Evaluate Google Document AI Form Parser on the Mendeley PDF ground truth."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from bfsi_google_sdp.entities import Finding
from bfsi_google_sdp.extractors import extract_pdf_pages
from bfsi_google_sdp.pdf_scrubber import write_redacted_pdf
from bfsi_google_sdp.single_file_run import compare_annotations, read_annotation_cells
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from src.evaluation_adapter import findings_from_parser_json
from src.form_parser import _google_form_parser_raw


RUN_VERSION = "document-parser-mendeley-v7-compact-annotations"
RESULT_HEADERS = [
    "Document Parser Detected Value", "Found", "Replacement Value",
    "Detection Source", "Parser Confidence", "Match Type",
    "Replacement Status", "Run Status", "Comparison Notes",
    "Detected Type", "Parser Entity Type", "Original Still Extractable (page)",
]
EXTRA_HEADERS = [
    "Document Filename", "Page #", "Detected Type", "Parser Entity Type",
    "Detected Value", "Replacement Value", "Detection Source",
    "Parser Confidence", "Replacement Status",
]


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def _annotation_results(google_values: list, page: int, findings: list[Finding]) -> list:
    detected, found, replacement, source, parser_type, _, match_type, status, leaked, notes = google_values
    match = next((item for item in findings if item.page_number == page and
                  item.text == detected and item.source == source and
                  item.info_type == parser_type), None)
    return [
        detected, int(bool(found)), replacement, source,
        match.entity_type if match else None,
        parser_type if match else None,
        round(match.score, 4) if match and source == "document-parser" else None,
        match_type, status, int(bool(leaked)) if leaked is not None else None, notes,
    ]


def _write_workbook(
    template: Path, output: Path, updates: list[dict], extras: list[list],
    documents: list[dict], processed_rows: int,
) -> None:
    workbook = load_workbook(template)
    sheet = workbook["PII Annotations"]
    # The review layout keeps ground-truth columns A:I. The three unused
    # source metadata columns J:L were removed in the reviewed workbook.
    sheet.delete_cols(10, 3)
    for column, header in enumerate(RESULT_HEADERS, start=10):
        sheet.cell(1, column).value = header
    for row in sheet.iter_rows(min_row=2, min_col=10, max_col=24):
        for cell in row:
            cell.value = None
    for update in updates:
        values = update["values"]
        status = values[8]
        notes = values[10]
        if status == "overlapping PDF text box covered by another detection":
            status = "Covered by overlapping replacement"
            notes = "; ".join(filter(None, [notes, "This detection was not drawn separately in the PDF."]))
        display_values = [
            values[0], values[1], values[2], values[3], values[6],
            values[7], status, "Completed", notes,
            values[4], values[5], values[9],
        ]
        for column, value in enumerate(display_values, start=10):
            cell = sheet.cell(update["row_number"], column)
            cell.value = value
            if column == 14 and isinstance(value, (int, float)):
                cell.number_format = "0.00"
        sheet.cell(update["row_number"], 11).fill = PatternFill(
            "solid", fgColor="E2F0D9" if values[1] else "FCE8E6"
        )
    processed_row_numbers = {update["row_number"] for update in updates}
    if processed_row_numbers != set(range(2, processed_rows + 2)):
        raise ValueError("The review workbook expects the first processed PDFs to occupy contiguous ground-truth rows")
    if sheet.max_row > processed_rows + 1:
        sheet.delete_rows(processed_rows + 2, sheet.max_row - processed_rows - 1)
    sheet.delete_cols(22, 3)
    sheet.freeze_panes = "J2"
    sheet.auto_filter.ref = f"A1:U{sheet.max_row}"
    sheet.row_dimensions[1].height = 36
    for column, width in {
        "J": 34, "K": 9, "L": 28, "M": 20, "N": 18, "O": 26,
        "P": 23, "Q": 16, "R": 58, "S": 18, "T": 20, "U": 22,
    }.items():
        sheet.column_dimensions[column].width = width
    for cell in sheet[1][9:21]:
        cell.fill = PatternFill("solid", fgColor="17365D")
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(wrap_text=True, vertical="center")

    for name in ("Summary", "PII Reference (Table 7.1)", "Extra Detections", "Run Summary"):
        if name in workbook:
            del workbook[name]
    extra = workbook.create_sheet("Extra Detections")
    extra.append(EXTRA_HEADERS)
    for item in extras:
        extra.append(item)
    extra.freeze_panes = "A2"
    extra.auto_filter.ref = f"A1:I{extra.max_row}"

    summary = workbook.create_sheet("Run Summary")
    summary.append([
        "Document", "Status", "Expected in scope", "Found", "Missed",
        "Annotation coverage", "Partial only", "Applied replacements",
        "Originals still extractable", "Card numbers remaining",
        "CVC/CVV remaining", "Extra detections", "Parser detections",
    ])
    for item in documents:
        summary.append([
            item["filename"], "completed", item["annotation_count"],
            item["found_count"], item["not_found_count"],
            item["found_count"] / item["annotation_count"] if item["annotation_count"] else None,
            item["partial_only_count"], item["applied_replacements"],
            item["originals_remaining"], item["card_number_remaining"],
            item["cvc_remaining"], item["extra_detections"], item["direct_findings"],
        ])
        summary.cell(summary.max_row, 6).number_format = "0.0%"
    totals = {key: sum(item[key] for item in documents) for key in (
        "annotation_count", "found_count", "not_found_count", "partial_only_count",
        "applied_replacements", "originals_remaining", "card_number_remaining",
        "cvc_remaining", "extra_detections", "direct_findings",
    )}
    summary.append([
        "Total", "completed", totals["annotation_count"], totals["found_count"],
        totals["not_found_count"], totals["found_count"] / totals["annotation_count"],
        totals["partial_only_count"], totals["applied_replacements"],
        totals["originals_remaining"], totals["card_number_remaining"],
        totals["cvc_remaining"], totals["extra_detections"], totals["direct_findings"],
    ])
    summary.cell(summary.max_row, 6).number_format = "0.0%"
    summary.append(["Found uses same-page, same-type full or partial matching. Partial-only matches are counted in Found and shown separately."])
    summary.append(["Parser misses remain missed even if their text is visible in the PDF. Card number and CVC leakage are checked separately."])
    summary.append(["Run version", RUN_VERSION])
    workbook.move_sheet(summary, offset=-2)
    workbook.active = 0
    summary.freeze_panes = "C2"
    summary.column_dimensions["A"].width = 38
    for column in range(2, 14):
        summary.column_dimensions[summary.cell(1, column).column_letter].width = 19
    summary.auto_filter.ref = f"A1:M{1 + len(documents)}"
    for target in (extra, summary):
        for cell in target[1]:
            cell.fill = PatternFill("solid", fgColor="17365D")
            cell.font = Font(bold=True, color="FFFFFF")
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    workbook.close()


def run(
    pdf_dir: Path, template: Path, output_dir: Path, *, limit: int,
    project_id: str | None, location: str | None,
    processor_id: str | None, credentials_file: Path | None,
    fixture_dir: Path | None = None,
    refresh_from_saved_response: bool = False,
) -> dict:
    if limit < 1:
        raise ValueError("limit must be positive")
    if not fixture_dir and not all((project_id, location, processor_id, credentials_file)):
        raise ValueError("Project, location, processor ID, and credential path are required")
    pdfs = sorted(pdf_dir.glob("*.pdf"))[:limit]
    if not pdfs:
        raise ValueError(f"No PDFs in {pdf_dir}")
    source_rows = read_annotation_cells(template)
    rows_by_file = defaultdict(list)
    for row in source_rows[1:]:
        name = row["cells"].get("B")
        if name:
            rows_by_file[str(name)].append(row)
    output_dir.mkdir(parents=True, exist_ok=True)
    updates: list[dict] = []
    extras: list[list] = []
    documents: list[dict] = []
    for index, source in enumerate(pdfs, start=1):
        if source.name not in rows_by_file:
            raise ValueError(f"No annotation rows for {source.name}")
        stem = source.stem
        raw = output_dir / f"{stem}_parser_raw.json"
        entities = output_dir / f"{stem}_parser_entities.json"
        findings_path = output_dir / f"{stem}_findings.json"
        report_path = output_dir / f"{stem}_report.json"
        pdf_output = output_dir / f"{stem}_scrubbed.pdf"
        source_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
        cache_key = {
            "run_version": RUN_VERSION, "source_sha256": source_sha256,
            "processor": "fixture" if fixture_dir else
            f"projects/{project_id}/locations/{location}/processors/{processor_id}",
        }
        cached = _read_json(report_path) if report_path.exists() else None
        if not refresh_from_saved_response and cached and all(cached.get(key) == value for key, value in cache_key.items()) and all(
            path.exists() for path in (raw, entities, findings_path, pdf_output)
        ):
            report = cached
            findings = [Finding(**item) for item in _read_json(findings_path)]
        else:
            reusable_raw = (
                not fixture_dir and cached and raw.exists()
                and cached.get("source_sha256") == source_sha256
                and cached.get("processor") == cache_key["processor"]
            )
            if refresh_from_saved_response and not reusable_raw:
                raise ValueError(f"No matching saved live parser response for {source.name}")
            if fixture_dir:
                fixture = fixture_dir / raw.name
                if not fixture.exists():
                    raise FileNotFoundError(fixture)
                raw.write_bytes(fixture.read_bytes())
            elif not reusable_raw:
                _google_form_parser_raw(
                    str(source), str(raw), project_id=project_id, processor_id=processor_id,
                    location=location, credentials_file=str(credentials_file),
                )
            findings = findings_from_parser_json(source, raw, entities)
            _write_json(findings_path, [item.as_dict() for item in findings])
            report = write_redacted_pdf(
                source, pdf_output, findings,
                seed=hashlib.sha256(f"document-parser|{source.name}".encode()).hexdigest(),
                layout_safe=True,
            )
            report.update(cache_key)
            report["direct_findings"] = sum(item.source == "document-parser" for item in findings)
            report["local_exact_matches"] = sum(item.source == "local-exact-match" for item in findings)
            _write_json(report_path, report)
        output_pages = extract_pdf_pages(pdf_output)
        comparison = compare_annotations(source_rows, source.name, findings, report, output_pages)
        card_number_remaining = cvc_remaining = 0
        for update in comparison["updates"]:
            source_row = source_rows[update["row_number"] - 1]["cells"]
            page = int(float(source_row["C"]))
            values = _annotation_results(update["values"], page, findings)
            original = str(source_row.get("G") or "")
            if str(source_row.get("D") or "") == "Credit/Debit Card Number":
                text = output_pages[page - 1] if 1 <= page <= len(output_pages) else ""
                number = re.search(r"\b\d{13,19}\b", original)
                code = re.search(r"\b(?:CVC|CVV):\s*\d{3,4}\b", original)
                number_left = bool(number and number.group() in text)
                code_left = bool(code and code.group() in text)
                card_number_remaining += int(number_left)
                cvc_remaining += int(code_left)
                details = [values[10]] if values[10] else []
                if number_left:
                    details.append("Card number remains extractable")
                if code_left:
                    details.append("CVC/CVV remains extractable")
                values[10] = "; ".join(details) or None
            updates.append({"row_number": update["row_number"], "values": values})
        for extra in comparison["extra_detections"]:
            match = next((item for item in findings if item.page_number == extra[1] and
                          item.entity_type == extra[2] and item.text == extra[4] and
                          item.source == extra[6]), None)
            extras.append([
                extra[0], extra[1], extra[2], extra[3], extra[4], extra[5], extra[6],
                round(match.score, 4) if match and match.source == "document-parser" else None,
                extra[9],
            ])
        documents.append({
            "filename": source.name, "pages": len(output_pages),
            "annotation_count": comparison["annotation_count"],
            "found_count": comparison["found_count"],
            "not_found_count": comparison["not_found_count"],
            "partial_only_count": comparison["partial_only_count"],
            "originals_remaining": comparison["annotation_originals_remaining"],
            "card_number_remaining": card_number_remaining,
            "cvc_remaining": cvc_remaining,
            "extra_detections": len(comparison["extra_detections"]),
            "direct_findings": report["direct_findings"],
            "local_exact_matches": report["local_exact_matches"],
            "applied_replacements": report["applied_replacements"],
            "unmatched_findings": report["unmatched_findings"],
            "output_pdf": str(pdf_output), "report_json": str(report_path),
        })
        _write_json(output_dir / "checkpoint.json", {
            **cache_key, "completed_documents": len(documents),
            "requested_documents": len(pdfs),
        })
        print(f"Scored {index}/{len(pdfs)}: {source.name}", flush=True)
    workbook_path = output_dir / "DocumentParser_Mendeley_PII_Results.xlsx"
    _write_workbook(template, workbook_path, updates, extras, documents, len(updates))
    by_type: dict[str, Counter] = defaultdict(Counter)
    for update in updates:
        source_row = source_rows[update["row_number"] - 1]["cells"]
        label = str(source_row.get("D") or "")
        by_type[label]["annotations"] += 1
        by_type[label]["found"] += update["values"][1]
        by_type[label]["originals_remaining"] += update["values"][9] or 0
    summary = {
        "run_version": RUN_VERSION, "source": "fixture" if fixture_dir else "google-document-ai-form-parser",
        "documents_processed": len(documents), "annotation_rows": len(updates),
        "found_count": sum(item["found_count"] for item in documents),
        "partial_only_count": sum(item["partial_only_count"] for item in documents),
        "originals_remaining": sum(item["originals_remaining"] for item in documents),
        "card_number_remaining": sum(item["card_number_remaining"] for item in documents),
        "cvc_remaining": sum(item["cvc_remaining"] for item in documents),
        "extra_detections": len(extras),
        "by_pii_type": {key: dict(value) for key, value in sorted(by_type.items())},
        "workbook": str(workbook_path), "documents": documents,
    }
    _write_json(output_dir / "summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf_dir", type=Path)
    parser.add_argument("google_mendeley_workbook", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--project-id")
    parser.add_argument("--location")
    parser.add_argument("--processor-id")
    parser.add_argument("--credentials-file", type=Path)
    parser.add_argument("--fixture-dir", type=Path, help="Offline parser JSON fixtures for development only")
    parser.add_argument("--refresh-from-saved-response", action="store_true", help="Rebuild findings, PDFs, and Excel from verified saved live parser responses")
    args = parser.parse_args()
    result = run(
        args.pdf_dir, args.google_mendeley_workbook, args.output_dir,
        limit=args.limit, project_id=args.project_id, location=args.location,
        processor_id=args.processor_id, credentials_file=args.credentials_file,
        fixture_dir=args.fixture_dir,
        refresh_from_saved_response=args.refresh_from_saved_response,
    )
    print(json.dumps({key: value for key, value in result.items() if key != "documents"}, indent=2))


if __name__ == "__main__":
    main()
