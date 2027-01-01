# Bulk metadata engine

The Python engine processes numeric patient-folder batches: it pseudonymizes
selected metadata, remaps patient-specific references, audits staged output, and
atomically publishes a new batch. Source files remain read-only.

Use **Python 3.10+ with pydicom 3.0.2**. From an installed checkout, try the
synthetic example described in the [root README](../README.md#try-it-with-synthetic-data):

```sh
python engine/engine.py --source .synthetic/input --scan
python engine/engine.py --source .synthetic/input --destination .synthetic/output
```

The destination must be new. Exact numeric folder names, including leading
zeros, become PatientName and PatientID. Read the [data-handling policy](../docs/DATA-HANDLING.md)
for supported object types, retained pixels/text/demographics, refusal
conditions, and pseudonymization limits. No patient data or Python runtime is
bundled in the source repository; the separately released macOS app bundles its
runtime.

The CLI writes JSON-line events; the complete list of flags, events, fields and
report keys is in the [engine interface reference](../docs/ENGINE-INTERFACE.md). Error
messages are fixed text for each condition; some add patient folder numbers,
counts and locations inside the batch, with parts that may identify a patient
hidden. Library diagnostic messages are not passed on. Completed output includes `anonymization-report.json` with
aggregate counts and self-audit status.

Preview 34/build 38 adds structured [audit coverage](../docs/AUDIT-COVERAGE.md)
to completed reports, including separate DICOM/sidecar statuses and retained-content
limitations. Existing report fields remain available.

Preview 35/build 39 adds [staging and journal protection](../docs/STAGING-JOURNAL-PROTECTION.md):
strict default-mode publication inventories and conservative recovery-record
updates. It does not enable sidecar processing or change the metadata policy.

Preview 37/build 41 changes only the engine: identity-bearing elements are now
cleared by dictionary VR as well as by the VR a file declares (policy label
2.0-build5 to 2.0-build6), and `--explain` and `--verify-output` are added. The
native app is unchanged and does not expose the new modes.

Preview 38/build 42 has policy 2.0-build7. It keeps short
text and binary values only for [listed attributes](../docs/DATA-HANDLING.md#short-text),
replaces the patient's [names, numbers and dates in labels](../docs/DATA-HANDLING.md#names-numbers-and-dates-in-labels),
removes unknown public attributes, caps patient age at `090Y` and writes three
de-identification markers. It can also leave out files and patient folders, and
list the text that stays, on request.

Preview 39/build 43 has policy 2.0-build8. It also stops a batch if one series is in
two patient folders or a file refers to a file in another patient folder, and gives each patient folder its
own new UIDs.

Preview 40/build 44 has policy 2.0-build9. It keeps two private values, the
[Philips MR scale intercept and slope](../docs/DATA-HANDLING.md#philips-mr-scale-values).
All other private attributes are still removed.

Preview 41/build 45 has policy 2.0-build10. It always leaves out
and counts [raw data files](../docs/DATA-HANDLING.md#leaving-files-out).

Preview 42/build 46 has policy 2.0-build11. The
[data handling page](../docs/DATA-HANDLING.md#what-differs-in-preview-41) lists what is new.

Preview 43/build 47 has policy 2.0-build12. It also keeps the private
[diffusion values](../docs/DATA-HANDLING.md#diffusion-values) that DICOM lists as safe.

Preview 45/build 49 has policy 2.0-build14. A JSON sidecar whose patient name does not fit the
images of its folder [stops the batch](../docs/DATA-HANDLING.md#json-sidecars-and-their-patient).

Preview 44/build 48 has policy 2.0-build13:

- Screen captures and dose or protocol pages stop the batch; `--leave-out annotated`
  leaves them out.
- A patient folder number of 5 digits or more that its files record needs
  `--accept-record-number`.
- MR or CT files without an image are left out and counted with the raw data.
- Siemens mosaic images keep their number of slices (0019,xx0A). This private
  attribute is not in DICOM PS3.15 Table E.3.10-1. Mosaic images that are written
  without it are counted.
- Ages above 89 years are replaced in labels. `90Y` alone stays, because it is
  also an isotope.
- RLE image data is searched too. Images compressed in a way that cannot be
  searched stop the batch.
- Lost diffusion values are also counted for United Imaging and for values in a
  Siemens CSA header.
- Images of a series are written in the order of their InstanceNumber.
- With sidecar cleaning, names, numbers and dates in sidecars are also hidden in
  labels, and a sidecar must [belong to its patient folder](../docs/MRI-JSON-SIDECARS.md).
- A cancelled run is not reported as damaged input.
- `--expect-folder` stops a run if the files of a patient folder changed since a scan.

Preview 36/build 40 adds [descriptor-pinned input reads](../docs/DESCRIPTOR-READS.md):
each patient-file read in scanning and processing uses one open descriptor, and a
path replaced after the regular-file check is rejected with the existing
input-changed message. Metadata-only changes are still accepted, and the metadata
policy is unchanged.

## Flags and events at a glance

Flags: `--source`, `--scan`, `--destination`, `--journal`, `--clean-json-sidecars`,
`--leave-out`, `--leave-out-patient`, `--list-labels` and `--summary` (see below),
`--accept-record-number`, `--expect-folder`, `--keep-intervals`, `--project-key FILE` and
`--create-project-key FILE` (see below),
`--verify-output DIR` (read-only, source-free re-audit; see below) and
`--explain FILE` (read-only explanation of one file; see below). `--explain` is
handled before normal argument parsing and takes a single file path and nothing
else. Each mode is mutually exclusive with the others as described in the
[interface reference](../docs/ENGINE-INTERFACE.md).

Events: `scan_progress`, `scan`, `progress`, `audit_progress`, `phase`, `complete`
and `error`, plus `sidecar_scan_progress`, `sidecar_progress` and
`sidecar_audit_progress` with `--clean-json-sidecars`, `kept_labels` with
`--list-labels`, `summary` with `--summary` and `project_key_created` with
`--create-project-key`. The additional terminal
events are `verify_complete` (`--verify-output`, never `complete`) and `explain`
(`--explain`, one JSON line).

## Leaving files out

One file that cannot be accepted stops the batch. To go on without it:

```sh
python engine/engine.py --source path/to/batch --destination path/to/output \
  --leave-out unsupported --leave-out annotated --leave-out-patient 00007
```

`unsupported` leaves out files of types that are not accepted, `annotated` images
that declare burned-in annotations, carry an overlay, or are screen captures or
dose or protocol pages, and `--leave-out-patient` one patient folder. The flags can be combined and repeated, and work with `--scan`
too. Without them only files without an image, such as raw data, and, with sidecar
cleaning, sidecars of a modality other than MR, such as CT or PT, are left out. When a batch stops, the `can_leave_out` field
of the `error` event says what they could take out.

Only whole series are left out, files that cannot be read whole only with their
patient folder, and everything still takes part in the checks between patient
folders; see
[data handling](../docs/DATA-HANDLING.md#leaving-files-out). The `scan` and
`complete` events and the report state what was left out.

## Keeping time intervals and using a project key

Both are off unless asked for.

```sh
python engine/engine.py --create-project-key path/to/project.key
python engine/engine.py --source path/to/batch --destination path/to/output \
  --keep-intervals --project-key path/to/project.key
```

`--keep-intervals` works with `--scan` and `--destination`. It moves the listed dates and times
of each patient folder by a secret number of days; see
[keeping time intervals](../docs/DATA-HANDLING.md#keeping-time-intervals) for what stays and what
can be worked out from it. `shift_dates.py` holds the rules and the check of what was written.

`--create-project-key` is used alone and writes a new key to a file that does not exist yet.
`--project-key` needs `--destination`. New UIDs, and with kept intervals the numbers of days,
are then derived from the key and the patient folder number, so later runs give the same ones for
folder numbers spelled the same way (`7` and `007` differ). Keep the key private and backed up,
never with the output; see
[later scans](../docs/DATA-HANDLING.md#adding-patients-and-later-scans). `project_key.py` makes,
reads and uses the key.

## Summary of a batch

`--summary` needs `--destination`. It adds one `summary` event with a readable text made from the
report: versions, counts, the rules applied and their limits, without paths, folder numbers or
label text. It is not stored.

## Listing the text that stays

With `--list-labels`, a run or a verification sends `kept_labels` events: every
different text kept in the output's
[short-text attributes](../docs/DATA-HANDLING.md#short-text), with the number of
files and patient folders it occurs in and up to 20 of those folder numbers. A long list
comes in parts (`part` of `parts`), and `complete` is false if not every text is listed, for
example beyond 100,000 entries. Read it before you share the output. Names,
numbers and dates that the files record, and ages above 89 years, are already replaced, but nicknames and
other people's names can remain. The list is not part of the report. It does not
cover coded strings, numbers or pixels.

## Verifying a published output folder

```sh
python engine/engine.py --verify-output path/to/output
```

This read-only mode needs no source. It re-runs the engine's own file-header and
dataset audit over every output DICOM file (with the patient taken from each
top-level folder), checks that the tree has exactly the engine layout and agrees
with `anonymization-report.json` (patient, series and file counts, policy
version, passed self-audit), checks the de-identification markers, counts again what
registrations refer to against the report, and checks that
every RTSTRUCT image reference (items of ContourImageSequence and
ReferencedImageSequence) resolves to an instance in the same patient folder, except
for as many missing images as the report states. Output made with an earlier policy version does not verify; use the engine that made it. It also rejects duplicate instance UIDs
and patient frames shared across folders. Nothing under the folder is written.

Events are the usual JSON lines (`scan`, `audit_progress`, `error` with fixed
text containing no path or value) plus one terminal `verify_complete` event with
the audited counts and a `tree_sha256` digest of the report, every DICOM file and every
cleaned sidecar, which can be recorded and compared later. It never emits `complete`. The terminal
event always states `source_uid_check: not_performed` and
`label_name_check: not_performed`: leaked source UIDs, and names in labels, can
only be found with the source. It is not an independent conformance check, since
it reuses the engine's own audit, and the report holds no per-file digests, so
it cannot detect an edit that stays audit-clean unless the `tree_sha256` from an
earlier run is compared. The number of missing images must be exactly the one in
the report, and a UID that two patient folders have in
common always fails, unless it names a class or another definition. Cleaned JSON sidecars are
checked too: their file names and numbering, count, sidecar policy, and that cleaning each file again leaves it as
it is. If dates were moved, the event states `date_shift_check: not_performed`, because the numbers
of days cannot be checked without the source. `--verify-output` can be combined with
`--list-labels` only.

## Explain mode

`python engine/engine.py --explain FILE` previews what a real run would do to one
file, without printing any dataset value and without writing anything. It uses
the same pinned read and `validate()` as a real run, then runs the engine's own
`clean()`, `hide_names()` and `mark()` on a deep copy with a throwaway UID map and a fixed UID factory, and
compares the copy with the original. One JSON line is printed: `event: explain`,
an `attributes` list (`path`, dictionary `keyword`, `vr`, `action`) and `counts`.

Actions are `removed`, `cleared`, `pseudonym` (PatientName/PatientID),
`uid_remapped`, `replaced`, `masked` and `changed`; unchanged attributes are only counted
as `retained`. `replaced` covers PatientAge, labels that get a fixed value (such as StructureSetLabel
and RTPlanLabel) and de-identification markers present in the input. `masked` is a
label in which a name, number, date or age above 89 was replaced. Nested items use tag paths such as `(0008,1140)[0]/(0008,1155)`;
elements removed with a parent sequence are only counted (`removed_with_parent`).
Private and unknown elements show an empty keyword and are never described by
creator or value. Refusals (unsupported type, overlays, unreadable file)
print an `error` event with a fixed text for the kind of problem, with exit code 1. A run
reports the problems of the whole batch together, in other words.

Explain covers `clean()`, `hide_names()` and `mark()` and lists only attributes
present in the input file, so markers that a real run adds are not listed. It
searches labels only for what this one file records; a run uses all files of the
patient folder and can replace more. Rebuilt file meta,
output naming and the self-audit are not part of the preview.

Rough, caveated synthetic-data timing figures and a manual benchmark script are in
[performance notes](../docs/PERFORMANCE.md); they are not a gate.

**Policy version:** 2.0-build15 (Preview 46/build 50). Preview 45/build 49 has 2.0-build14. App preview/build numbers are separate. The project README says
[what has been checked](../README.md#what-has-been-checked).
