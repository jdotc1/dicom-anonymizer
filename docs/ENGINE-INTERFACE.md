# Engine interface reference

This page describes the command-line interface of `engine/engine.py`: its flags,
the JSON-line events written to standard output, and the keys of
`anonymization-report.json`. It describes Preview 46 (engine policy
2.0-build15). Preview 45 has 2.0-build14, without the flags `--keep-intervals`,
`--project-key`, `--create-project-key` and `--summary`, the events `summary` and
`project_key_created`, registrations and their report keys, the fields and keys
`time_intervals`, `time_steps_removed`, `unused_bits_cleared`,
`unused_bits_unclear`, `project_key`, `sidecar_files_audited` and
`date_shift_check`, the fields `folders`, `part` and `parts` of `kept_labels`
and the kind `no_header`; its `--verify-output` refuses output with cleaned JSON
sidecars. Preview 44 has 2.0-build13 and the same interface as Preview 45.
Preview 43 has 2.0-build12, which also lacks the flags
`--accept-record-number` and `--expect-folder`, the fields `state`,
`record_numbers`, `record_numbers_accepted`, `batch_changed` and
`mosaics_without_count`, and the kinds `screen_capture` and `compression`;
Preview 42 has 2.0-build11 and the same interface as Preview 43. The facts here were first confirmed from a single run of
the [synthetic example](../README.md#try-it-with-synthetic-data), plus one run
with a synthetic JSON sidecar and one run against an existing destination. A
conformance test (`tests/test_engine_interface.py`) fails if an event name or
report key is added or removed in the engine without this page changing.

## Compatibility

Consumers must ignore event names, event fields and report keys they do not
recognize. Existing documented names and fields are kept within a policy version,
but this page is a description of current behavior, not a stability guarantee
beyond that sentence; the maintainer decides any wider compatibility promise.

## Flags

| Flag | Meaning |
| --- | --- |
| `--source PATH` | Required except with `--verify-output` and `--create-project-key`. Folder of numeric patient folders. Read-only. |
| `--scan` | Required unless `--destination`, `--verify-output` or `--create-project-key` is given (mutually exclusive). Reports counts and writes nothing. |
| `--destination PATH` | Required unless `--scan`, `--verify-output` or `--create-project-key` is given. Must not exist; the parent must exist. |
| `--verify-output DIR` | Read-only, source-free re-audit of a published output folder; mutually exclusive with `--scan`, `--destination`, `--create-project-key`, `--source`, `--journal`, `--keep-intervals`, `--project-key`, `--clean-json-sidecars`, the `--leave-out` flags, `--accept-record-number`, `--expect-folder` and `--summary`. Ends with `verify_complete`, never `complete`. Of the references, it checks those of structure sets and registrations: every image of a structure set must be in the same patient folder, except for as many missing images as the report states, and what the report states about registrations must be what is counted again. Cleaned JSON sidecars are checked too: their names and numbers, their number against the report, the sidecar policy of the report, which must be that of this engine, and each file, which cleaning again must leave byte for byte as it is. `verify_complete` counts them in `sidecar_files_audited`, and `tree_sha256` includes them, the sidecars of each patient folder after its series. A check that fails unexpectedly says only that it could not be completed. Cannot search labels for names, because that needs the source. Output made with an earlier policy version does not verify; use the engine that made it. Not an independent conformance check. Output with [moved dates](DATA-HANDLING.md#keeping-time-intervals) adds `date_shift_check` (`not_performed`) to `verify_complete`. |
| `--journal PATH` | Optional, with `--destination`. Private recovery record (mode 0600). Never copied into output or reports. |
| `--clean-json-sidecars` | Optional. Also writes cleaned MRI JSON sidecar copies (policy `mri-physical-v1`, see [MRI JSON sidecars](MRI-JSON-SIDECARS.md)). |
| `--leave-out KIND` | Optional, repeatable. `unsupported` [leaves out](DATA-HANDLING.md#leaving-files-out) files of types that are not accepted, `annotated` images that declare burned-in annotations, carry an overlay, or are screen captures or dose or protocol pages. Only whole series are left out. |
| `--leave-out-patient FOLDER` | Optional, repeatable. Leaves out one patient folder, given by its number exactly as the folder is named. A number that is not in the batch is an error. |
| `--keep-intervals` | Optional, with `--scan` or `--destination`. Moves the listed dates of each patient folder back by a secret number of days instead of emptying them, and counts times from the first of each day ([rules and limits](DATA-HANDLING.md#keeping-time-intervals)). |
| `--project-key FILE` | Optional, with `--destination` only. Derives new UIDs from the private key in this file, and with `--keep-intervals` the number of days, so that [later runs fit earlier output](DATA-HANDLING.md#adding-patients-and-later-scans). The file is read once, before the input is scanned. It must be a regular file, not a symbolic link, outside the input and output folders, of at most 1024 bytes: `DICOM-Anonymizer-Project-Key-1`, a space, 64 lower-case hexadecimal digits and a line feed (trailing blanks, CRLF or no line end are accepted). |
| `--create-project-key FILE` | Alone, without other flags. Writes a new key file (mode 0600) and never overwrites. Ends with `project_key_created` or `error`. |
| `--list-labels` | Optional, with `--destination` or `--verify-output`. Adds `kept_labels` events that list the text kept in the output, for review. That text comes from the files and can identify a patient, so treat the output of the command like the files. |
| `--summary` | Optional, with `--destination`. Adds one `summary` event with a readable account of the batch. |
| `--accept-record-number FOLDER` | Optional, repeatable, with `--destination`. Processes this patient folder although its number (5 digits or more, zeros in front included) is also recorded in their files: as an ID, accession or similar number, or as a date. Without it for each such folder the run stops after the `scan` event, because the folder number is written to the output as patient name and ID. IDs that this engine wrote in an earlier run do not count. |
| `--expect-folder FOLDER=STATE` | Optional, with `--destination`. Repeat it for every patient folder to be written. `STATE` is the `state` of the folder in an earlier `scan` event. The run stops if the DICOM files to be written are no longer the same (location, size and modification time), and if a folder to be written is not named or a named one is missing. Give the same `--leave-out` flags as for that scan. |

Exit status is 0 on success, 1 after an `error` event and 2 if the command line is refused: an unknown flag, a missing argument, a `--leave-out` value that is not listed, or flags that cannot be used together. A `--leave-out-patient` value that is not a folder of the batch, and an `--expect-folder` value that does not match, end in an `error` event and status 1.

`--explain FILE` is a separate read-only mode handled before argument parsing: it takes one file path, prints a single value-free `explain` JSON line (a per-attribute action list and counts) and writes nothing. It applies the cleaning steps and the output markers, and lists attributes present in the input file. It searches labels only for what this one file records; a run uses all files of the patient folder. It is described in the [engine guide](../engine/README.md#explain-mode).

## Output format

Standard output carries one JSON object per line. Every object has an `event`
string. Nothing else is written to standard output; library diagnostics are
suppressed. Counters never decrease within one event name during a run.

## Events

Fields marked optional appear only in the stated case.

| Event | Fields |
| --- | --- |
| `scan_progress` | `files_examined`, `folders_examined`. Traversal counts, including excluded files. Throttled; first and last are always sent. |
| `sidecar_scan_progress` | `files_examined`, `folders_examined`. Only with `--clean-json-sidecars`. |
| `scan` | `patients` (list of `id`, `files`, `series` and `state`, a hexadecimal value for the DICOM files of the folder that are to be written, for `--expect-folder`), `total_files`, `excluded_files`; `sidecar_files` only with `--clean-json-sidecars`; `left_out` only with a `--leave-out` flag or if files without an image or sidecars were left out, described below; `record_numbers` only if there are such folders: an object whose `patients` lists the patient folders whose number their files record (see `--accept-record-number`); `mosaics_without_count` only if there are such images: the number of MR mosaic images that are written without their slice count; `time_intervals` only with `--keep-intervals`: an object with `folders_moved`, `folders_not_moved` (no valid date, a birth date that is not 8 digits, or an age above 89 could be worked out) and `values_not_kept` (listed values in files of moved folders that are not kept: written empty, or in a sequence that is removed); `diffusion_values_removed` only if there are such images: the number of MR images whose [b-value or direction](DATA-HANDLING.md#diffusion-values) is stored only in private attributes that are removed; `time_steps_removed` only if there are such images: the number of images in MR and CT series whose [time step](DATA-HANDLING.md#time-steps-of-dynamic-series) is lost with the dates and times (with `--keep-intervals` only where the moved values do not keep it); `unused_bits_cleared` and `unused_bits_unclear` only if there are such images: the number of uncompressed images whose data above the [stored bits](DATA-HANDLING.md#unused-bits-in-uncompressed-images) is removed, and the number that keep it because the header cannot be relied on. Terminal event of `--scan`. With `--verify-output`, `patients` have no `state`, and `excluded_files` counts what macOS added to the folders (`.DS_Store` and `._` files). |
| `progress` | `patient_id`, `processed`, `total_files`. Sent every 10 files and at the end. |
| `sidecar_progress` | `processed`, `total_files`. Only with `--clean-json-sidecars`. |
| `audit_progress` | `audited_files`, `total_files`. First event has `audited_files` 0. |
| `sidecar_audit_progress` | `audited_files`, `total_files`. Only with `--clean-json-sidecars`. |
| `phase` | `name`. Currently only `finalizing`, sent before the report is written and output published. |
| `summary` | `text`: a readable account of the batch as lines of plain text: versions, counts, the rules applied, what was lost or changed (with `--keep-intervals` also the patient folders moved and not moved and the values not kept), what is not in the output and the checks and their limits. Made from the report, so it has no paths, folder numbers or label text. Only with `--summary`, after publication and before `kept_labels` and `complete`. |
| `kept_labels` | `labels` (list of `attribute`, `text`, `files`, `patients`, `folders`): every different text in the attributes that [keep short text](DATA-HANDLING.md#short-text), with the number of files and patient folders it occurs in, and in `folders` the numbers of up to 20 of these folders, the first in Finder order; `part`, `parts`: a long list comes in several events, numbered from 1, each with at most 5000 entries and about 4 MiB (a short or empty list is part 1 of 1); `complete`, the same in every part: false if the list stops at 100,000 entries or an entry is too long to be listed. Only with `--list-labels`, the parts one after the other directly before the terminal event. The only event that lists text from the files. The `message` of an `error` can quote series numbers and descriptions, with recorded names and numbers masked. |
| `complete` | `processed`, `total_files`, `patients`, `excluded_files`, `audited_files`, `masked_labels` (number of different labels in which a name, number, date or age above 89 was replaced), `rtstruct_image_references`, and if there are any `registration_references` and `registrations_without_frame` (as in the report); `sidecar_files`, `sidecar_audited_files` only with `--clean-json-sidecars`; `left_out`, `diffusion_values_removed`, `mosaics_without_count`, `time_steps_removed`, `unused_bits_cleared`, `unused_bits_unclear` and `time_intervals` as in the `scan` event; `record_numbers_accepted` only if there are such folders: their number; `project_key` (true) only with `--project-key`. |
| `project_key_created` | No fields. Terminal event of `--create-project-key`. It names neither the file nor the key. |
| `error` | `message`, `cancelled`, `cleanup_failed`; optional `staging_path` (cleanup failed and its path is confirmed), `output_published` (true if output was published anyway), `output_issue` (`space`, `permissions`, `unavailable`, `conflict` or `unknown`), and for `space` only `required_bytes` and `available_bytes`. When the scan found files or patient folders it cannot accept, also `blocked_files`, `unsupported_types`, `empty_folders`, `problems`, `problems_not_listed` and `can_leave_out`, described below. `record_numbers` (as in the `scan` event, with the folders that were not accepted) if the run stopped for want of `--accept-record-number`; `batch_changed` (true) if it stopped because of `--expect-folder`. A conflict between or inside patient folders, without such files or folders, has only `can_leave_out`; its `message` names the folders. |

Ordering and termination: a `--scan` run ends with exactly one `scan` event
(unless it ends with `error`). A processing run emits `scan` first, then
`progress`, optional `sidecar_progress`, `audit_progress`, optional
`sidecar_audit_progress`, `phase`, optional `summary` and optional `kept_labels` events, and ends with
exactly one of `complete` or `error`. A `--verify-output` run emits `scan`,
`audit_progress` and optional `kept_labels` events and ends with exactly one of
`verify_complete` or `error`. A `--create-project-key` run ends with
`project_key_created` or `error`. After `error` no `complete` follows. Progress events may be interleaved
with earlier phases only as listed here.

After a cancel request (SIGINT or SIGTERM) before publication begins, the
`error` event has `cancelled` true, also if the interruption looked like a
damaged file, unless cleanup failed.

Error text contains no absolute input path or library diagnostic message; a
sidecar that cannot be parsed has a fixed text too. Reports about input files,
folder assignment and sidecars can name patient folder numbers and locations
inside the batch. Parts of a location that match a name or number recorded in the
files (also long study, admission, record and trial subject numbers), or that look
like a date or a long number, are replaced by `…`
([what is compared](DATA-HANDLING.md#files-that-cannot-be-accepted)). Other
error text is fixed per condition, apart from patient folder numbers, counts, the
name of a listed sidecar field and the invalid number constant of a sidecar
(such as `NaN`).
`staging_path` is a local output-side location only.

### Fields of `verify_complete`

Terminal event of a `--verify-output` run that found nothing wrong.

| Field | Meaning |
| --- | --- |
| `files_audited` | DICOM files checked. |
| `patients` | Number of patient folders. |
| `report_policy_version` | Policy version of the report, which is that of this engine. |
| `rtstruct_files` | Number of structure sets. |
| `rtstruct_references_resolved`, `rtstruct_references_missing` | Images that the structure sets refer to that are in the output, and that are not, as the report states. |
| `report_cross_check` | `passed`. |
| `tree_sha256` | One hash over the report, the DICOM files and the JSON sidecars. |
| `sidecar_files_audited` | Cleaned JSON sidecars checked; 0 if there are none. |
| `source_uid_check`, `label_name_check`, `independent_conformance_check` | `not_performed`. |
| `date_shift_check` | Only for output with moved dates: `not_performed`. |

### Fields for files that cannot be accepted

The scan reads the whole batch before it stops, so one `error` event covers every
such file.

| Field | Meaning |
| --- | --- |
| `blocked_files` | Object: kind of problem and number of files. Kinds: `unsupported`, `incomplete`, `no_image`, `surplus`, `unreadable`, `identifiers`, `transfer_syntax`, `no_header` (a data set without the DICOM file header), `compression` (an image compressed in a way that cannot be searched; accepted are uncompressed, JPEG, JPEG-LS, JPEG 2000 and RLE), `burned_in`, `overlay`, `screen_capture` (an MR or CT screen capture or dose or protocol page). Files without an image, such as raw data (`raw_data`), are never counted here, because they are left out. |
| `unsupported_types` | Object: modality code and number of files. Codes the engine has no name for are counted as `other`. `RTPLAN` stands for RT Ion Plan; an RT Dose, RT Plan or REG modality with any other class is `other`. |
| `empty_folders` | Number of patient folders without a readable DICOM file, or with nothing but files without an image. |
| `problems` | List with one entry per location, at most 5000 entries and about 4 MiB: `kind`, `files`, `place` (text for display), `patient` (patient folder). `path` is the location inside the batch and is present only when nothing in it had to be hidden. `types` is present only for `unsupported`. |
| `problems_not_listed` | Number of locations beyond those listed. |
| `can_leave_out` | What the `--leave-out` flags could still take out so that the rest goes on: `unsupported` and `annotated` (number of files), `patients` (patient folders with any other of these problems) and `patients_left` (number of patient folders that would still have output without all of these). A file in a series with accepted files counts as another problem. Absent if no file of the batch can be accepted. `patients` includes every folder involved in a conflict between or inside patient folders, apart from those already left out; the batch goes on only if all of them are left out. A conflict that appears only once files left out by type or annotation, or files that cannot be processed in a folder left out as a whole, take part in the checks is not included yet. |

### Fields for what was left out

`left_out` states what the `--leave-out` flags took out of the batch, and how many files without an image and sidecars of a modality other than MR were left out.
Those are always left out, so the object can appear without a flag. Files without
an image are Raw Data Storage files and MR or CT files that hold no image, such as
scanner protocols, documents and reports.

| Field | Meaning |
| --- | --- |
| `patient_folders` | Number of patient folders without output: those named by `--leave-out-patient`, and those that lost every file to `--leave-out`, or to it and as files without an image. |
| `files` | All DICOM files left out. |
| `unsupported_types` | Object: modality code and number of files left out by `--leave-out unsupported`. |
| `annotated` | Number of files left out by `--leave-out annotated`. |
| `raw_data` | Number of files without an image left out, raw data files among them. Needs no flag. |
| `sidecars` | Number of JSON sidecars left out; 0 without `--clean-json-sidecars`. |
| `patients` | List of `id` and `files` for the patient folders without output. Only in the `scan` event, not in `complete` or the report. |

Files in a folder named by `--leave-out-patient` are counted in `files` only, not by type or as files without an image.

## Report keys

`anonymization-report.json` in the published folder has these top-level keys.

| Key | Meaning |
| --- | --- |
| `policy` | Object describing the engine policy; its `version` field is the policy version. |
| `software` | `pydicom` and `python` versions. |
| `patients` | Per-patient aggregate counts. |
| `patient_count` | Number of patients. |
| `total_files` | Supported DICOM files processed. |
| `excluded_files` | Files that are not DICOM images or plans, such as sidecars and system files. Files that are left out are counted only in `left_out`. |
| `masked_labels` | Object: attribute and number of different labels in which a [name, number or date](DATA-HANDLING.md#names-numbers-and-dates-in-labels) was replaced, counted for each patient folder. Empty if there were none. The labels are not shown. |
| `rtstruct_image_references` | How many images the structure sets refer to, counted once for each structure set: `in_output` (written in the same patient folder), `not_in_output` (not written) and `in_other_patient` (written in another patient folder; always 0, because such a structure set stops the batch). |
| `registration_references` | Only if a registration was written. How many instances the registrations refer to, counted once for each registration: `in_output`, `not_in_output` and `in_other_patient` (always 0), as for structure sets. See [registrations](DATA-HANDLING.md#registrations). |
| `registrations_without_frame` | Only if above 0: the number of registrations with a frame of reference that no written MR, CT or RT Dose file of the patient has. |
| `diffusion_values_removed` | Only if there are such images; as in the `scan` event. |
| `time_intervals` | Only with `--keep-intervals`; as in the `scan` event. `policy.dates_times` then describes the moved dates. |
| `left_out` | Only with a `--leave-out` flag or if files without an image or sidecars were left out. The [fields above](#fields-for-what-was-left-out) without `patients`. |
| `project_key` | Only with `--project-key`: true. `policy.uids` then says that new UIDs come from a private project key. The key, its file and anything derived from the key alone appear nowhere. |
| `self_audit` | Staged-output audit summary: `result`, `files_audited`, `checks`. |
| `audit_coverage` | Structured coverage, `schema_version` 1; see [audit coverage](AUDIT-COVERAGE.md). Keys: `schema_version`, `dicom`, `json_sidecars`, `retained_content`, `not_assessed`. |
| `json_sidecars` | Only with `--clean-json-sidecars`. Value-free aggregate sidecar summary. |

The `policy` object holds short descriptions, not settings. Since 2.0-build7 it
includes `policy.patient_age`, `policy.binary_and_unknown` and `policy.labels`. The list
`audit_coverage.retained_content.dicom_attributes` names every text attribute
that can hold source text; in Preview 37 it lists examples only.

Five further keys appear only in some runs. `mosaics_without_count`, `time_steps_removed`,
`unused_bits_cleared` and `unused_bits_unclear` are as in the `scan` event. `record_numbers_accepted` is the number of patient folders whose
number their files record and that were processed with
`--accept-record-number`; the folders are not listed.

See also [data handling](DATA-HANDLING.md) for policy scope and the
[engine guide](../engine/README.md).
