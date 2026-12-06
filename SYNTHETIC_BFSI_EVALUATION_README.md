# Synthetic BFSI v3 Form Parser evaluation

`evaluate_synthetic_bfsi.py` uses Google Document AI Form Parser for detection.
The local sibling `bfsi_google_sdp` package supplies PDF redaction and dummy
values; its Google SDP detection service is not called.

Input: `generated_bfsi_docs/synthetic_bfsi_dataset_20261105_203528_v3/pdf`
and the adjacent `annotations.csv`. The dataset contains 300 PDFs and 3,120
annotation rows. The `Other` category is excluded from PII coverage, as in the
existing Synthetic BFSI results. Every annotation remains visible in the
workbook with an `Excluded` status where applicable.

Run from `<workspace-directory>` after installing
`bfsi_document_parser/requirements-evaluation.txt` and the sibling
`bfsi_google_sdp` package in the same Python environment:

```powershell
& .\bfsi_document_parser\.venv\Scripts\python.exe .\bfsi_document_parser\evaluate_synthetic_bfsi.py `
  .\generated_bfsi_docs\synthetic_bfsi_dataset_20261105_203528_v3 `
  --output-dir .\bfsi_document_parser\output\synthetic_bfsi_v3 --limit 5 `
  --project-id PROJECT_ID --location REGION --processor-id PROCESSOR_ID `
  --credentials-file 'PATH_TO_VALID_SERVICE_ACCOUNT_JSON'
```

Increase `--limit` to continue the same run. Matching saved parser responses,
findings, PDFs, and reports are reused when the source PDF hash, processor, and
run version match. A code-only layout change can regenerate local output from
verified saved parser responses without another Google call.

To review every document type, use `--per-type 5` in place of `--limit 5`.
This selects the first five PDFs of each of the ten document types, including
the original five cheques, for a 50-document balanced review. Previously saved
PDFs and parser responses are reused.

For the complete 300-PDF dataset, use `--limit 300`. The parser's saved raw
responses are reused when regenerating the PDFs or revising the local scoring.
The shared synthetic value generator rejects a dummy value equal to its source.

`PII Annotations` matches ground-truth values to parser findings on the same
page and at the same PDF location. It records `Full`, `Partial`, `Missed`, or
`Excluded`; `Found` is 1 for a full or partial value match regardless of the
parser's entity type. The detected type remains visible for review. `Run Summary`
separately counts detected values and values replaced with dummy data whose
original is absent at the annotated location. `Extra Detections` lists findings
not assigned to an included ground-truth row. The workbook also records whether
the original value remains searchable at its annotated location in the scrubbed
PDF. Parser misses can remain visible, so review leakage before distribution.
