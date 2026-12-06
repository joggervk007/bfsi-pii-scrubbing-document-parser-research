"""Compare phone detection for original-PDF and CSV-rendered Mendeley runs."""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

from openpyxl import load_workbook


def _phone_entities(path: Path, value: str) -> list[str]:
    digits = re.sub(r"\D", "", value)
    entities = json.loads(path.read_text(encoding="utf-8"))
    return [entity["text"] for entity in entities
            if entity["type"] == "phone" and
            digits in re.sub(r"\D", "", entity["text"])]


def compare(pdf_workbook: Path, pdf_dir: Path, csv_workbook: Path,
            csv_dir: Path, output_dir: Path, limit: int) -> dict:
    pdf_wb = load_workbook(pdf_workbook, read_only=True, data_only=True)
    csv_wb = load_workbook(csv_workbook, read_only=True, data_only=True)
    pdf_rows = list(pdf_wb["PII Annotations"].values)
    pdf_cols = {name: index for index, name in enumerate(pdf_rows[0])}
    csv_rows = list(csv_wb["PII Annotations"].values)
    csv_cols = {name: index for index, name in enumerate(csv_rows[0])}
    pdf_by_doc: dict[str, list] = {}
    csv_by_doc: dict[str, list] = {}
    for row in pdf_rows[1:]:
        if row[pdf_cols["PII Type (Table 7.1)"]] == "Phone Number":
            pdf_by_doc.setdefault(row[pdf_cols["Document Filename"]], []).append(row)
    for row in csv_rows[1:]:
        if row[csv_cols["Ground-truth type"]] == "Phone Number":
            csv_by_doc.setdefault(row[csv_cols["Document"]], []).append(row)

    details = []
    for index in range(1, limit + 1):
        stem = f"Mendeley_{index:03}"
        filename = f"{stem}.pdf"
        original = pdf_by_doc.get(filename, [])
        converted = csv_by_doc.get(filename, [])
        if len(original) != 2 or len(converted) != 2:
            raise ValueError(f"Expected two phone annotations per run for {filename}")
        value = original[0][pdf_cols["Original Text (exact match from document)"]]
        if any(row[pdf_cols["Original Text (exact match from document)"]] != value for row in original):
            raise ValueError(f"PDF phone values differ within {filename}")
        if any(row[csv_cols["Ground-truth value"]] != value for row in converted):
            raise ValueError(f"PDF/CSV phone ground truth differs for {filename}")
        pdf_hits = _phone_entities(pdf_dir / f"{stem}_parser_entities.json", value)
        csv_hits = _phone_entities(csv_dir / f"{stem}_parser_entities.json", value)
        details.append({
            "document": filename,
            "phone": value,
            "pdf_phone_entity": bool(pdf_hits),
            "csv_phone_entity": bool(csv_hits),
            "pdf_detected_value": " | ".join(pdf_hits),
            "csv_detected_value": " | ".join(csv_hits),
            "pdf_original_still_extractable_occurrences": sum(
                int(row[pdf_cols["Original Still Extractable (page)"]] or 0)
                for row in original
            ),
            "csv_full_occurrences": sum(row[csv_cols["Match status"]] == "Full"
                                        for row in converted),
            "csv_partial_occurrences": sum(row[csv_cols["Match status"]] == "Partial"
                                           for row in converted),
            "csv_missed_occurrences": sum(row[csv_cols["Match status"]] == "Missed"
                                          for row in converted),
        })
    output_dir.mkdir(parents=True, exist_ok=True)
    detail_path = output_dir / f"Mendeley_PDF_vs_CSV_Phone_1-{limit}.csv"
    with detail_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(details[0]))
        writer.writeheader()
        writer.writerows(details)
    summary = {
        "documents": limit,
        "phone_values": len(details),
        "phone_annotations": len(details) * 2,
        "pdf_phone_entity_values": sum(row["pdf_phone_entity"] for row in details),
        "csv_phone_entity_values": sum(row["csv_phone_entity"] for row in details),
        "both_detected_values": sum(row["pdf_phone_entity"] and row["csv_phone_entity"]
                                    for row in details),
        "pdf_only_values": sum(row["pdf_phone_entity"] and not row["csv_phone_entity"]
                               for row in details),
        "csv_only_values": sum(row["csv_phone_entity"] and not row["pdf_phone_entity"]
                               for row in details),
        "neither_detected_values": sum(not row["pdf_phone_entity"] and
                                       not row["csv_phone_entity"] for row in details),
        "pdf_original_still_extractable_occurrences": sum(
            row["pdf_original_still_extractable_occurrences"] for row in details
        ),
        "csv_full_occurrences": sum(row["csv_full_occurrences"] for row in details),
        "csv_partial_occurrences": sum(row["csv_partial_occurrences"] for row in details),
        "csv_missed_occurrences": sum(row["csv_missed_occurrences"] for row in details),
        "detail_file": detail_path.name,
    }
    (output_dir / f"Mendeley_PDF_vs_CSV_Phone_1-{limit}_Summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    pdf_wb.close()
    csv_wb.close()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf_workbook", type=Path)
    parser.add_argument("pdf_dir", type=Path)
    parser.add_argument("csv_workbook", type=Path)
    parser.add_argument("csv_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    print(json.dumps(compare(args.pdf_workbook, args.pdf_dir, args.csv_workbook,
                             args.csv_dir, args.output_dir, args.limit), indent=2))


if __name__ == "__main__":
    main()
