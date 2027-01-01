# Audit coverage in batch reports

Delivered in Preview 34/build 38. This increment adds reporting only: the public
interface, supported inputs, metadata policy, audit enforcement and default-off
JSON-sidecar setting remain unchanged.

Since Preview 38 (engine policy 2.0-build7),
`retained_content.dicom_attributes` is the complete list of text attributes that
can hold source text, no longer examples, `retained_content.payloads` also names
coded strings and patient demographics, and `dicom.checks` lists the added audit
checks. `not_assessed.retained_text_identity` states what is searched in labels.
See [data handling](DATA-HANDLING.md). The rest of this page describes
Preview 34.

Since Preview 44 (engine policy 2.0-build13), the check and payload
lists also name the slice count of Siemens mosaic images, which DICOM PS3.15 Table
E.3.10-1 does not list. The report can also hold `mosaics_without_count`, the number
of mosaic images whose number of slices is unknown in the output, and
`record_numbers_accepted`, the number of patient folders whose number is recorded in
their files and was confirmed for the run.

Since Preview 46 (engine policy 2.0-build15), the report can also hold
`time_steps_removed`, `unused_bits_cleared`, `unused_bits_unclear`,
`registration_references`, `registrations_without_frame`, `time_intervals` and
`project_key`, each only where it applies.

## Report contract

Completed batches include an additive `audit_coverage` object in
`anonymization-report.json`. Its `schema_version` is `1`. Existing top-level
fields, the `self_audit` result/counts and the optional `json_sidecars` section
remain available. Consumers should tolerate unknown report keys. This is a scope
description, not a certification or a per-file inventory of retained attributes.

| Field | Meaning |
| --- | --- |
| `dicom.result` | `passed` after the existing staged-file audit returns; `skipped` when DICOM auditing was explicitly disabled. |
| `dicom.files_written` / `files_audited` | Separate output and audit counts. A skipped audit has zero audited files. |
| `dicom.checks` | The existing descriptive check list, now also naming the already-enforced zeroed preamble, rebuilt file metadata and present StructureSetLabel normalization. Empty when skipped. These descriptions are human-readable, not stable check identifiers. |
| `json_sidecars.enabled` | Whether optional JSON-sidecar processing was requested for this batch. |
| `json_sidecars.result` | `not_requested` when disabled; `passed` after the existing enabled sidecar audit returns, including a zero-file pass. |
| `json_sidecars.files_written` / `files_audited` | Separate sidecar counts; zero does not by itself imply that sidecar processing was disabled. |
| `retained_content` | Numeric folder-identifier retention and examples of retained attributes and payloads requiring review. No original values are copied into this section. |
| `not_assessed` | Named limitations for pixel/contour identity, retained text, DICOM conformance, reference closure, other companion formats and external linkability. |

The DICOM `audit=False` option does not disable the independently required audit
of enabled sidecars. Their statuses are therefore reported separately. A failed
audit continues to block publication; this addition does not create a failure
report or allow a partially audited batch to publish through a new path.

The check descriptions cover actual enforced invariants. They do not claim full
DICOM IOD validation, complete reference closure, geometric alignment, independent
recalculation of encoded file-meta group length, removal of image text/faces, or
anonymity of retained ROI labels and contour geometry. Existing policy and
sidecar-specific report sections remain the authority for their detailed rules.

## Focused evidence

Five new synthetic report-boundary tests exercise the real engine and completed
JSON output: default-off sidecars, explicitly skipped DICOM auditing, enabled
sidecars, enabled sidecars with no matching files, and enabled sidecars while
DICOM auditing is skipped. Assertions cover truthful counts/status, retained
limitations, compatibility of existing report fields, and absence of source
paths, filenames and synthetic source identities from the report.

All five first failed because coverage was absent, then passed with the additive
report. Temporary generated inputs and outputs are removed after each case.
Accepted cleaner, independent-audit, sidecar, recovery, worker, native, runtime,
dependency and icon evidence is reused. No native source changed, so no native
build was repeated. Headless engine coverage does not establish live interface
acceptance.
