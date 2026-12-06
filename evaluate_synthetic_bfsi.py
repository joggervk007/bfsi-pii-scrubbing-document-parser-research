"""Evaluate Google Document AI Form Parser on Synthetic BFSI v3 PDFs."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf
from bfsi_google_sdp.entities import Finding
from bfsi_google_sdp.ground_truth import normalize_label
from bfsi_google_sdp.pdf_scrubber import write_redacted_pdf
from bfsi_google_sdp.single_file_run import finding_key, match_kind
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from src.evaluation_adapter import findings_from_parser_json
from src.form_parser import _google_form_parser_raw


RUN_VERSION = "document-parser-synthetic-bfsi-v4-distinct-replacements"
RESULT_HEADERS = [
    "PDF", "Page", "Label", "Ground-truth type", "Category", "Ground-truth value",
    "Match status", "Found", "Detected value", "Detected type", "Parser entity type",
    "Parser confidence", "Detection source", "Replacement", "Write-back status",
    "Original remains at location", "PDF X", "PDF Y", "PDF width", "PDF height",
    "Document type",
]
EXTRA_HEADERS = [
    "PDF", "Page", "Detected value", "Detected type", "Parser entity type",
    "Parser confidence", "Detection source", "Replacement status",
]


def _json(path: Path, value=None):
    if value is None:
        return json.loads(path.read_text(encoding="utf-8"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def _annotations(path: Path) -> dict[str, list[dict]]:
    by_file: dict[str, list[dict]] = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            name = Path(row["pdf_path"].replace("\\", "/")).name
            by_file[name].append(row)
    return by_file


def _overlap(left: pymupdf.Rect, right: pymupdf.Rect | None) -> float:
    if right is None:
        return 0.0
    return (left & right).get_area() / max(min(left.get_area(), right.get_area()), 1e-6)


def _annotation_rect(row: dict, page_height: float) -> pymupdf.Rect:
    x, y, width, height = (float(row[key]) for key in ("x", "y", "width", "height"))
    return pymupdf.Rect(x, page_height - y - height, x + width, page_height - y)


def _finding_rects(page: pymupdf.Page, value: str) -> list[pymupdf.Rect]:
    rects = list(page.search_for(value))
    if not rects and "\n" in value:
        rects = list(page.search_for(" ".join(value.split())))
    return rects


def _score_file(source: Path, output: Path, annotations: list[dict], findings: list[Finding], report: dict):
    rows: list[list] = []
    extras: list[list] = []
    with pymupdf.open(source) as original, pymupdf.open(output) as scrubbed:
        available = set(range(len(findings)))
        locations: dict[int, list[pymupdf.Rect]] = {}
        for index, finding in enumerate(findings):
            if 1 <= finding.page_number <= len(original):
                locations[index] = _finding_rects(original[finding.page_number - 1], finding.text)
        for annotation in annotations:
            page_number = int(float(annotation["page"]))
            if not 1 <= page_number <= len(original):
                raise ValueError(f"Invalid ground-truth page in {source.name}")
            page = original[page_number - 1]
            box = _annotation_rect(annotation, page.rect.height)
            value = annotation["text"]
            expected_type = normalize_label(annotation["pii_type"])
            included = annotation["pii_category"] != "Other"
            candidates = []
            for index in available if included else ():
                finding = findings[index]
                if finding.page_number != page_number:
                    continue
                kind = match_kind(value, finding.text)
                overlap = max((_overlap(box, rect) for rect in locations.get(index, [])), default=0.0)
                if kind and overlap >= 0.5:
                    candidates.append((
                        finding.entity_type != expected_type,
                        kind == "Partial only",
                        finding.source != "document-parser",
                        -overlap, index, kind,
                    ))
            chosen = min(candidates) if candidates else None
            if chosen:
                index = chosen[4]
                available.remove(index)
                finding = findings[index]
                status = "Partial" if chosen[1] else "Full"
                found = 1
            else:
                finding = None
                status = "Excluded" if not included else "Missed"
                found = None if not included else 0
            placements = [
                item for item in report["applied"]
                if finding is not None and item["page_number"] == page_number
                and match_kind(value, item["text"])
                and _overlap(box, pymupdf.Rect(item["rect"])) >= 0.5
            ]
            remaining = any(_overlap(box, rect) >= 0.5 for rect in _finding_rects(
                scrubbed[page_number - 1], value
            ))
            rows.append([
                source.name, page_number, annotation["label"], annotation["pii_type"],
                annotation["pii_category"], value, status, found,
                finding.text if finding else None, finding.entity_type if finding else None,
                finding.info_type if finding else None,
                round(finding.score, 4) if finding and finding.source == "document-parser" else None,
                finding.source if finding else None,
                " | ".join(dict.fromkeys(item["replacement"] for item in placements)) or None,
                "Applied" if placements else "No linked placement",
                "Yes" if remaining else "No",
                *(float(annotation[key]) for key in ("x", "y", "width", "height")),
                annotation["document_type"],
            ])
        for index in sorted(available):
            finding = findings[index]
            key = finding_key(finding.as_dict())
            applied = any(finding_key(item) == key for item in report["applied"])
            extras.append([
                source.name, finding.page_number, finding.text, finding.entity_type,
                finding.info_type,
                round(finding.score, 4) if finding.source == "document-parser" else None,
                finding.source, "Applied" if applied else "No linked placement",
            ])
    return rows, extras


def _write_workbook(path: Path, rows: list[list], extras: list[list], documents: list[dict]):
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Run Summary"
    summary.append([
        "Document", "Status", "Expected in scope", "Detected", "Replaced", "Missed",
        "Excluded", "Detection coverage", "Scrub coverage", "Applied placements",
        "Originals remain", "Extra detections",
    ])
    for item in documents:
        summary.append([
            item["filename"], "completed", item["expected"], item["found"],
            item["replaced"], item["missed"], item["excluded"],
            item["found"] / item["expected"] if item["expected"] else None,
            item["replaced"] / item["expected"] if item["expected"] else None,
            item["applied_placements"], item["originals_remain"], item["extra_detections"],
        ])
        for column in (8, 9):
            summary.cell(summary.max_row, column).number_format = "0.0%"
    totals = {key: sum(item[key] for item in documents) for key in (
        "expected", "found", "replaced", "missed", "excluded", "applied_placements",
        "originals_remain", "extra_detections",
    )}
    summary.append([
        "Total", "completed", totals["expected"], totals["found"], totals["replaced"],
        totals["missed"], totals["excluded"],
        totals["found"] / totals["expected"] if totals["expected"] else None,
        totals["replaced"] / totals["expected"] if totals["expected"] else None,
        totals["applied_placements"], totals["originals_remain"], totals["extra_detections"],
    ])
    for column in (8, 9):
        summary.cell(summary.max_row, column).number_format = "0.0%"
    summary.append(["Detected counts same-location value matches regardless of parser type. Replaced requires a linked dummy value and no original at that location. Other annotations are excluded."])
    summary.append(["A parser miss may remain visible in a scrubbed PDF. Review leakage before distribution."])
    summary.append(["Run version", RUN_VERSION])
    summary.freeze_panes = "C2"
    summary.auto_filter.ref = f"A1:L{1 + len(documents)}"
    summary.column_dimensions["A"].width = 55
    for column in "BCDEFGHIJKL":
        summary.column_dimensions[column].width = 18

    annotations_sheet = workbook.create_sheet("PII Annotations")
    annotations_sheet.append(RESULT_HEADERS)
    for row in rows:
        annotations_sheet.append(row)
        if row[7] is not None:
            annotations_sheet.cell(annotations_sheet.max_row, 8).fill = PatternFill(
                "solid", fgColor="E2F0D9" if row[7] else "FCE8E6"
            )
    annotations_sheet.freeze_panes = "G2"
    annotations_sheet.auto_filter.ref = f"A1:U{annotations_sheet.max_row}"
    for column, width in {
        "A": 55, "B": 8, "C": 18, "D": 23, "E": 18, "F": 34,
        "G": 16, "H": 9, "I": 32, "J": 19, "K": 19, "L": 18,
        "M": 20, "N": 31, "O": 23, "P": 24, "U": 24,
    }.items():
        annotations_sheet.column_dimensions[column].width = width

    extras_sheet = workbook.create_sheet("Extra Detections")
    extras_sheet.append(EXTRA_HEADERS)
    for row in extras:
        extras_sheet.append(row)
    extras_sheet.freeze_panes = "A2"
    extras_sheet.auto_filter.ref = f"A1:H{extras_sheet.max_row}"
    extras_sheet.column_dimensions["A"].width = 55
    extras_sheet.column_dimensions["C"].width = 35
    for sheet in workbook:
        sheet.row_dimensions[1].height = 34
        for cell in sheet[1]:
            cell.fill = PatternFill("solid", fgColor="17365D")
            cell.font = Font(bold=True, color="FFFFFF")
            cell.alignment = Alignment(wrap_text=True, vertical="center")
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    workbook.close()


def run(dataset_dir: Path, output_dir: Path, *, limit: int, project_id: str,
        location: str, processor_id: str, credentials_file: Path,
        per_type: int | None = None) -> dict:
    all_pdfs = sorted((dataset_dir / "pdf").glob("*.pdf"))
    by_file = _annotations(dataset_dir / "annotations.csv")
    if per_type is None:
        pdfs = all_pdfs[:limit]
    else:
        selected_counts: Counter[str] = Counter()
        pdfs = []
        for source in all_pdfs:
            annotations = by_file.get(source.name)
            if not annotations:
                raise ValueError(f"No annotations for {source.name}")
            document_type = annotations[0]["document_type"]
            if selected_counts[document_type] < per_type:
                pdfs.append(source)
                selected_counts[document_type] += 1
        if len(set(selected_counts.values())) != 1 or per_type not in selected_counts.values():
            raise ValueError(f"Insufficient PDFs for {per_type} per document type: {dict(selected_counts)}")
    if not pdfs:
        raise ValueError("No Synthetic BFSI PDFs found")
    output_dir.mkdir(parents=True, exist_ok=True)
    processor = f"projects/{project_id}/locations/{location}/processors/{processor_id}"
    all_rows: list[list] = []
    all_extras: list[list] = []
    documents: list[dict] = []
    for index, source in enumerate(pdfs, 1):
        annotations = by_file.get(source.name)
        if not annotations:
            raise ValueError(f"No annotations for {source.name}")
        stem = source.stem
        raw = output_dir / f"{stem}_parser_raw.json"
        entities = output_dir / f"{stem}_parser_entities.json"
        findings_path = output_dir / f"{stem}_findings.json"
        output_pdf = output_dir / f"{stem}_scrubbed.pdf"
        report_path = output_dir / f"{stem}_report.json"
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        cached = _json(report_path) if report_path.exists() else None
        key = {"run_version": RUN_VERSION, "source_sha256": source_hash, "processor": processor}
        if cached and all(cached.get(k) == v for k, v in key.items()) and all(
            p.exists() for p in (raw, entities, findings_path, output_pdf)
        ):
            findings = [Finding(**item) for item in _json(findings_path)]
            report = cached
        else:
            reusable_raw = cached and raw.exists() and cached.get("source_sha256") == source_hash and cached.get("processor") == processor
            if not reusable_raw:
                _google_form_parser_raw(str(source), str(raw), project_id=project_id,
                                        processor_id=processor_id, location=location,
                                        credentials_file=str(credentials_file))
            findings = findings_from_parser_json(source, raw, entities)
            _json(findings_path, [item.as_dict() for item in findings])
            report = write_redacted_pdf(source, output_pdf, findings,
                                        seed=hashlib.sha256(f"document-parser|{source.name}".encode()).hexdigest(),
                                        layout_safe=True)
            report.update(key)
            _json(report_path, report)
        rows, extras = _score_file(source, output_pdf, annotations, findings, report)
        counts = Counter(row[6] for row in rows)
        document = {
            "filename": source.name, "expected": len(rows) - counts["Excluded"],
            "found": counts["Full"] + counts["Partial"],
            "replaced": sum(row[6] in ("Full", "Partial") and row[14] == "Applied"
                            and row[15] == "No" and bool(row[13]) for row in rows),
            "missed": counts["Missed"],
            "excluded": counts["Excluded"],
            "applied_placements": report["applied_replacements"],
            "originals_remain": sum(row[15] == "Yes" and row[6] != "Excluded" for row in rows),
            "extra_detections": len(extras),
        }
        if document["expected"] != document["found"] + document["missed"]:
            raise AssertionError(f"Scoring count mismatch for {source.name}")
        all_rows.extend(rows)
        all_extras.extend(extras)
        documents.append(document)
        _json(output_dir / "checkpoint.json", {"run_version": RUN_VERSION, "completed_documents": len(documents),
                                                 "requested_documents": len(pdfs), "last_document": source.name})
        print(f"Scored {index}/{len(pdfs)}: {source.name}", flush=True)
    workbook = output_dir / "DocumentParser_Synthetic_BFSI_PDF_Results.xlsx"
    _write_workbook(workbook, all_rows, all_extras, documents)
    totals = Counter({key: sum(item[key] for item in documents) for key in (
        "expected", "found", "replaced", "missed", "excluded", "originals_remain", "extra_detections"
    )})
    summary = {"run_version": RUN_VERSION, "source": "google-document-ai-form-parser",
               "documents_processed": len(documents), "annotation_rows": len(all_rows),
               **dict(totals), "workbook": str(workbook), "documents": documents}
    _json(output_dir / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--per-type", type=int, help="Select this many PDFs from each document type")
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--location", required=True)
    parser.add_argument("--processor-id", required=True)
    parser.add_argument("--credentials-file", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.dataset_dir, args.output_dir, limit=args.limit,
                 project_id=args.project_id, location=args.location,
                 processor_id=args.processor_id, credentials_file=args.credentials_file,
                 per_type=args.per_type)
    print(json.dumps({key: value for key, value in result.items() if key != "documents"}, indent=2))


if __name__ == "__main__":
    main()
