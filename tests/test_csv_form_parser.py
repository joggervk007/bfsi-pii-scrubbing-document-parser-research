"""Local tests for the CSV-to-Form-Parser adapter."""

import csv
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from bfsi_google_sdp.entities import Finding

from src.csv_form_parser import (
    occurrences, read_document_csv, render_text_pdf, substitute_findings,
    write_document_csv,
)
from evaluate_mendeley_csv import _score_document


class CsvFormParserTests(unittest.TestCase):
    def test_one_record_csv_round_trip_and_rendering(self):
        text = "Document 001\nDear Ryan Edwards,\ncontact person@example.com.\n"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "Mendeley_001.csv"
            write_document_csv(source, "Mendeley_001.pdf", text)
            self.assertEqual(read_document_csv(source), ("Mendeley_001.pdf", text))
            with source.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(len(list(csv.reader(handle))), 2)
            rendered = root / "rendered.pdf"
            render_text_pdf(text, rendered)
            with pymupdf.open(rendered) as pdf:
                self.assertEqual(len(pdf), 1)
                self.assertIn("Ryan Edwards", pdf[0].get_text())

    def test_repeated_name_is_replaced_without_changing_surrounding_text(self):
        text = "Dear Ryan Edwards, please contact Ryan Edwards tomorrow."
        finding = Finding("PERSON", "person", "Ryan Edwards", 1, 0, 12,
                          "Not applicable", 0.9, "document-parser")
        output, placements, unmatched = substitute_findings(text, [finding], "pilot-seed")
        self.assertEqual(len(placements), 2)
        self.assertEqual(unmatched, [])
        self.assertNotIn("Ryan Edwards", output)
        self.assertEqual(len(re.findall(re.escape(placements[0]["replacement"]), output)), 2)
        self.assertTrue(output.startswith("Dear "))
        self.assertTrue(output.endswith(" tomorrow."))
        self.assertEqual(len(occurrences(text, "Ryan   Edwards")), 2)

    def test_annotation_distinguishes_full_and_partial_replacement(self):
        text = "Palmer, Huang and Cortez card 1234567890123456"
        findings = [
            Finding("PERSON", "person", "Palmer,", 1, None, None,
                    "Not applicable", 0.9, "document-parser"),
            Finding("PERSON", "person", "Huang and Cortez", 1, None, None,
                    "Not applicable", 0.9, "document-parser"),
            Finding("DATE_TIME", "date_time", "1234", 1, None, None,
                    "Not applicable", 0.9, "document-parser"),
        ]
        _, placements, _ = substitute_findings(text, findings, "split-seed")
        rows, _ = _score_document("Mendeley_001.pdf", text, [
            {"page": 1, "type": "Organisation/Company", "value": "Palmer, Huang and Cortez"},
            {"page": 1, "type": "Credit/Debit Card Number", "value": "1234567890123456"},
        ], placements)
        self.assertEqual([row[4] for row in rows], ["Full", "Partial"])
        self.assertEqual([row[5] for row in rows], [1, 1])
        self.assertEqual([row[13] for row in rows], ["No", "Yes"])


if __name__ == "__main__":
    unittest.main()
