# Mendeley CSV Form Parser evaluation

Each input CSV has one document record with `document_filename` and `full_text` columns. The evaluation runner renders that text as a searchable PDF, sends the rendered PDF to the configured Google Document AI Form Parser, maps its findings back to the original text, and writes a scrubbed **CSV copy**. The original CSV and PDF are not changed. This measures the existing Form Parser path on CSV-held text; Google Form Parser does not ingest CSV directly.

## Pilot command (first five CSVs)

Run from this repository with the Python environment used for the document-parser evaluation:

```powershell
python .\evaluate_mendeley_csv.py "<mendeley>\full_text_csv" "<mendeley>\Mendeley_PII_Ground_Truth.xlsx" --output-dir "<results>\Document Parser Mendeley CSV Results" --limit 5 --project-id "<project-id>" --location "<location>" --processor-id "<processor-id>" --credentials-file "<service-account-json>"
```

The output folder contains `DocumentParser_Mendeley_CSV_Results.xlsx`, `summary.json`, and for each source document a `_scrubbed.csv`, `_rendered_input.pdf`, `_parser_raw.json`, `_parser_entities.json`, `_findings.json`, and `_report.json` file. The raw response and report are retained so a rerun can refresh scoring without another cloud call when the input hash and processor are unchanged. The service-account file is read from disk and is never copied into the results.

The workbook has **Run Summary**, **PII Annotations**, and **Extra Replacements** tabs. Each ground-truth annotation is `Full` if every letter and digit in its original span was replaced, `Partial` if some were replaced, or `Missed` if none were replaced. **Any overlap** counts Full and Partial, including incidental short overlaps; it is not a reliable PII detection rate. The detail sheet records alphanumeric coverage and type agreement separately. A Partial item may retain sensitive text and requires review. The rendered PDFs are detection inputs, not scrubbed PDF outputs.

The one-record CSV layout, fixed-width PDF rendering, finding substitution, and Full/Partial/Missed scoring are covered by `tests/test_csv_form_parser.py`.

For a 50-document run, change `--limit 5` to `--limit 50` and reuse the same output folder. Matching source hashes and processor IDs reuse saved raw responses for completed files. Run `compare_mendeley_phone_runs.py` with the original-PDF workbook and raw-results folder plus the CSV workbook and raw-results folder to generate a per-document phone comparison CSV and JSON summary. That comparison uses the parser's actual `phone` entities, not the workbook's Any overlap count.
