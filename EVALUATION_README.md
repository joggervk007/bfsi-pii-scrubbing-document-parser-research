# Mendeley Form Parser evaluation

This local pilot retains Google Document AI Form Parser as the detection method.
The batch runner uses the sibling `bfsi_google_sdp` package only for local PDF
redaction, synthetic generation, and the same ground-truth comparison policy
used by the other result workbooks. It does not call Google Sensitive Data
Protection or Azure Blob Storage.

The source archive included a service-account key. It was not restored into
this repository. The original PDF writer drew visible white overlays and left
original text extractable; the evaluation runner uses actual PDF redactions.

From `<workspace-directory>`, create an environment and
install the evaluation dependencies and local PDF tools:

```powershell
python -m venv .\bfsi_document_parser\.venv
& .\bfsi_document_parser\.venv\Scripts\python.exe -m pip install -r .\bfsi_document_parser\requirements-evaluation.txt
& .\bfsi_document_parser\.venv\Scripts\python.exe -m pip install -e .\bfsi_google_sdp
```

Then run a pilot:

```powershell
& .\bfsi_document_parser\.venv\Scripts\python.exe .\bfsi_document_parser\evaluate_mendeley.py `
  '<mendeley-dataset-directory>\pdfs' `
  '<results-workbook>' `
  --output-dir '.\bfsi_document_parser\output\mendeley_pilot' --limit 5 `
  --project-id PROJECT_ID --location REGION --processor-id PROCESSOR_ID `
  --credentials-file 'PATH_TO_VALID_SERVICE_ACCOUNT_JSON'
```

The output folder contains raw parser JSON, normalized findings, scrub reports,
scrubbed PDFs, `summary.json`, and `DocumentParser_Mendeley_PII_Results.xlsx`.
PDF placement uses the `layout_safe` option in the sibling `bfsi_google_sdp`
writer. Each exact PDF text box receives one dummy value at the source font
and near the source size. The replacement is chosen to fit the measured box;
overlapping detections are recorded as covered rather than joined into one
long replacement. Keep the sibling package updated when sharing this runner.
After a code-only layout change, the runner can regenerate PDFs and scoring
from its saved live parser JSON when the input PDF hash and processor match;
it does not need to send those PDFs to Document AI again.
Use `--refresh-from-saved-response` to force that local regeneration even when
the current run version is already cached. It requires a matching saved live
response for every requested PDF and fails rather than calling Document AI.
The review workbook contains only the processed PDFs (90 annotation rows for a
five-file pilot), plus `Extra Detections` and `Run Summary`. It preserves the 16
ground-truth fields through column I of the Google SDP Mendeley workbook and adds detected
value and type, parser type and confidence, replacement status, leakage check,
extra detections, and a run summary. The annotation results begin in column J,
matching the OCR/LLM Mendeley workbook pattern: `Found` is 1 or 0 on every
processed row, and `Replacement Status` says `Not detected` for parser misses.
`Run Summary` lists each PDF with found, missed, and coverage counts.

Do not use `--fixture-dir` for research results. It is for offline development
and marks the summary source as `fixture`.
