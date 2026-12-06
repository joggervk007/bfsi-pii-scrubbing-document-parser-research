"""Evaluate Form Parser on Mendeley one-record CSVs via text-PDF rendering."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from bfsi_google_sdp.entities import Finding
from bfsi_google_sdp.ground_truth import normalize_label
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from src.csv_form_parser import (
    document_seed, occurrences, read_document_csv, render_text_pdf,
    substitute_findings, write_document_csv,
)
from src.evaluation_adapter import findings_from_parser_json
from src.form_parser import _google_form_parser_raw


RUN_VERSION = "document-parser-mendeley-csv-v3-explicit-overlap"


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _annotations(workbook_path: Path) -> dict[str, list[dict]]:
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    sheet = workbook["PII Annotations"]
    rows = sheet.values
    header = list(next(rows))
    lookup = {value: index for index, value in enumerate(header) if value}
    required = ("Document Filename", "Page #", "PII Type (Table 7.1)",
                "Original Text (exact match from document)")
    if any(field not in lookup for field in required):
        raise ValueError("Unexpected Mendeley ground-truth layout")
    result: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        name = row[lookup["Document Filename"]]
        if name:
            result[str(name)].append({
                "page": row[lookup["Page #"]],
                "type": str(row[lookup["PII Type (Table 7.1)"]] or ""),
                "value": str(row[lookup["Original Text (exact match from document)"]] or ""),
            })
    workbook.close()
    return result


def _score_document(filename: str, original: str, annotations: list[dict],
                    placements: list[dict]) -> tuple[list[list], list[list]]:
    annotation_rows: list[list] = []
    linked = set()
    occurrence_index: Counter[str] = Counter()
    for item in annotations:
        value = item["value"]
        key = value.casefold()
        spans = occurrences(original, value)
        index = occurrence_index[key]
        occurrence_index[key] += 1
        if index >= len(spans):
            raise ValueError(f"Cannot locate annotation occurrence {index + 1} of {value!r} in {filename}")
        start, end = spans[index]
        overlapping = []
        for placement_index, placement in enumerate(placements):
            if max(start, placement["start"]) < min(end, placement["end"]):
                overlapping.append((placement_index, placement))
        significant = {position for position in range(start, end) if original[position].isalnum()}
        covered = {
            position for position in significant
            if any(placement["start"] <= position < placement["end"] for _, placement in overlapping)
        }
        if not covered:
            status = "Missed"
        elif covered == significant:
            status = "Full"
        else:
            status = "Partial"
        linked.update(index for index, _ in overlapping)
        detected_values = " | ".join(dict.fromkeys(
            placement["detected_value"] for _, placement in overlapping
        )) or None
        detected_types = " | ".join(dict.fromkeys(
            placement["detected_type"] for _, placement in overlapping
        )) or None
        parser_types = " | ".join(dict.fromkeys(
            placement["parser_type"] for _, placement in overlapping
        )) or None
        replacements = " | ".join(dict.fromkeys(
            placement["replacement"] for _, placement in overlapping
        )) or None
        sources = " | ".join(dict.fromkeys(
            placement["source"] for _, placement in overlapping
        )) or None
        annotation_rows.append([
            filename, item["page"], item["type"], value,
            status, int(status != "Missed"), detected_values, detected_types,
            parser_types,
            round(max(placement["confidence"] for _, placement in overlapping), 4)
            if overlapping else None,
            sources, replacements,
            "Applied" if overlapping else "No linked replacement",
            "No" if status == "Full" else "Yes",
            int(any(placement["detected_type"] == normalize_label(item["type"])
                    for _, placement in overlapping)) if overlapping else None,
            start, end, len(covered) / len(significant) if significant else 0,
        ])
    extras = [
        [filename, placement["detected_value"], placement["detected_type"],
         placement["parser_type"], placement["replacement"], placement["source"]]
        for index, placement in enumerate(placements) if index not in linked
    ]
    return annotation_rows, extras


def _write_workbook(path: Path, rows: list[list], extras: list[list], documents: list[dict]) -> None:
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Run Summary"
    summary.append(("Document", "Status", "Ground-truth rows", "Any overlap",
                    "Fully replaced", "Partial", "Missed", "Overlap rate",
                    "Full replacement rate", "Applied replacements", "Extra replacements",
                    "Parser findings", "Unmapped findings"))
    for item in documents:
        summary.append((item["filename"], "completed", item["expected"], item["found"],
                        item["replaced"], item["partial"], item["missed"],
                        item["found"] / item["expected"], item["replaced"] / item["expected"],
                        item["placements"], item["extras"], item["findings"], item["unmapped"]))
        for column in (8, 9):
            summary.cell(summary.max_row, column).number_format = "0.0%"
    totals = {key: sum(item[key] for item in documents) for key in
              ("expected", "found", "replaced", "partial", "missed", "placements", "extras", "findings", "unmapped")}
    summary.append(("Total", "completed", totals["expected"], totals["found"],
                    totals["replaced"], totals["partial"], totals["missed"],
                    totals["found"] / totals["expected"], totals["replaced"] / totals["expected"],
                    totals["placements"], totals["extras"], totals["findings"], totals["unmapped"]))
    for column in (8, 9):
        summary.cell(summary.max_row, column).number_format = "0.0%"
    summary.append(("CSV text was rendered as a searchable PDF for Form Parser detection; replacements were written to a CSV copy.",))
    summary.append(("Any overlap includes even short incidental overlaps, regardless of parser type. It is not a reliable PII detection rate. Full replacement requires every letter and digit in the annotated span to be replaced; type agreement is separate.",))
    summary.append(("Run version", RUN_VERSION))
    summary.freeze_panes = "C2"
    summary.auto_filter.ref = f"A1:M{len(documents) + 1}"
    summary.column_dimensions["A"].width = 48
    for column in "BCDEFGHIJKLM":
        summary.column_dimensions[column].width = 19

    detail = workbook.create_sheet("PII Annotations")
    detail.append(("Document", "Page", "Ground-truth type", "Ground-truth value",
                   "Match status", "Any overlap", "Detected value", "Detected type",
                   "Parser entity type", "Parser confidence", "Detection source",
                   "Replacement", "Write-back status", "Unreplaced chars",
                   "Type agrees", "Text start", "Text end", "Alnum coverage"))
    for row in rows:
        detail.append(row)
        detail.cell(detail.max_row, 18).number_format = "0.0%"
        detail.cell(detail.max_row, 6).fill = PatternFill(
            "solid", fgColor="E2F0D9" if row[5] else "FCE8E6"
        )
    detail.freeze_panes = "E2"
    detail.auto_filter.ref = f"A1:R{detail.max_row}"
    for column, width in {"A": 48, "C": 24, "D": 42, "E": 16, "G": 40,
                          "H": 20, "I": 20, "K": 22, "L": 42, "M": 23, "R": 18}.items():
        detail.column_dimensions[column].width = width

    extra_sheet = workbook.create_sheet("Extra Replacements")
    extra_sheet.append(("Document", "Detected value", "Detected type", "Parser entity type",
                        "Replacement", "Detection source"))
    for row in extras:
        extra_sheet.append(row)
    extra_sheet.freeze_panes = "A2"
    extra_sheet.auto_filter.ref = f"A1:F{extra_sheet.max_row}"
    extra_sheet.column_dimensions["A"].width = 48
    for column in "BE":
        extra_sheet.column_dimensions[column].width = 40

    for sheet in workbook:
        sheet.row_dimensions[1].height = 33
        for cell in sheet[1]:
            cell.fill = PatternFill("solid", fgColor="17365D")
            cell.font = Font(bold=True, color="FFFFFF")
            cell.alignment = Alignment(wrap_text=True, vertical="center")
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    workbook.close()


def run(csv_dir: Path, ground_truth: Path, output_dir: Path, *, limit: int,
        project_id: str, location: str, processor_id: str, credentials_file: Path) -> dict:
    sources = sorted(csv_dir.glob("Mendeley_*.csv"))[:limit]
    if len(sources) != limit or limit < 1:
        raise ValueError(f"Expected {limit} source CSVs in {csv_dir}")
    truth = _annotations(ground_truth)
    output_dir.mkdir(parents=True, exist_ok=True)
    processor = f"projects/{project_id}/locations/{location}/processors/{processor_id}"
    rows: list[list] = []
    extras: list[list] = []
    documents: list[dict] = []
    for index, source in enumerate(sources, 1):
        filename, original = read_document_csv(source)
        annotations = truth.get(filename)
        if not annotations:
            raise ValueError(f"No ground truth for {filename}")
        rendered = output_dir / f"{source.stem}_rendered_input.pdf"
        raw = output_dir / f"{source.stem}_parser_raw.json"
        entities = output_dir / f"{source.stem}_parser_entities.json"
        findings_path = output_dir / f"{source.stem}_findings.json"
        scrubbed = output_dir / f"{source.stem}_scrubbed.csv"
        report_path = output_dir / f"{source.stem}_report.json"
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        key = {"run_version": RUN_VERSION, "source_sha256": source_hash, "processor": processor}
        cached = _read_json(report_path) if report_path.exists() else None
        if cached and all(cached.get(field) == value for field, value in key.items()) and all(
            path.exists() for path in (rendered, raw, entities, findings_path, scrubbed)
        ):
            findings = [Finding(**item) for item in _read_json(findings_path)]
            report = cached
        else:
            render_text_pdf(original, rendered)
            reusable_raw = (cached and raw.exists() and cached.get("source_sha256") == source_hash
                            and cached.get("processor") == processor)
            if not reusable_raw:
                _google_form_parser_raw(str(rendered), str(raw), project_id=project_id,
                                        location=location, processor_id=processor_id,
                                        credentials_file=str(credentials_file))
            findings = findings_from_parser_json(rendered, raw, entities)
            _write_json(findings_path, [item.as_dict() for item in findings])
            substituted, placements, unmatched = substitute_findings(
                original, findings, document_seed(filename)
            )
            write_document_csv(scrubbed, filename, substituted)
            if read_document_csv(scrubbed) != (filename, substituted):
                raise AssertionError(f"CSV round-trip failed for {filename}")
            report = {**key, "placements": placements, "unmatched_findings": unmatched,
                      "parser_findings": len(findings), "applied_replacements": len(placements)}
            _write_json(report_path, report)
        document_rows, document_extras = _score_document(filename, original, annotations,
                                                          report["placements"])
        counts = Counter(row[4] for row in document_rows)
        document = {"filename": filename, "expected": len(document_rows),
                    "found": counts["Full"] + counts["Partial"],
                    "replaced": counts["Full"], "partial": counts["Partial"],
                    "missed": counts["Missed"],
                    "placements": len(report["placements"]), "extras": len(document_extras),
                    "findings": len(findings), "unmapped": len(report["unmatched_findings"])}
        if document["expected"] != document["replaced"] + document["partial"] + document["missed"]:
            raise AssertionError(f"Scoring mismatch for {filename}")
        rows.extend(document_rows)
        extras.extend(document_extras)
        documents.append(document)
        _write_json(output_dir / "checkpoint.json", {"run_version": RUN_VERSION,
                    "completed_documents": len(documents), "requested_documents": len(sources),
                    "last_document": filename})
        print(f"Scored {index}/{len(sources)}: {filename}", flush=True)
    workbook = output_dir / "DocumentParser_Mendeley_CSV_Results.xlsx"
    _write_workbook(workbook, rows, extras, documents)
    summary = {"run_version": RUN_VERSION, "documents_processed": len(documents),
               "ground_truth_rows": len(rows), "found": sum(x["found"] for x in documents),
               "fully_replaced": sum(x["replaced"] for x in documents),
               "partial": sum(x["partial"] for x in documents),
               "missed": sum(x["missed"] for x in documents),
               "applied_replacements": sum(x["placements"] for x in documents),
               "extra_replacements": len(extras), "workbook": str(workbook),
               "documents": documents}
    _write_json(output_dir / "summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_dir", type=Path)
    parser.add_argument("ground_truth", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--location", required=True)
    parser.add_argument("--processor-id", required=True)
    parser.add_argument("--credentials-file", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.csv_dir, args.ground_truth, args.output_dir, limit=args.limit,
                 project_id=args.project_id, location=args.location,
                 processor_id=args.processor_id, credentials_file=args.credentials_file)
    print(json.dumps({key: value for key, value in result.items() if key != "documents"}, indent=2))


if __name__ == "__main__":
    main()
