# Roadmap

Status: active development. The latest release is version 2.1 (app build 51, engine
policy 2.0-build15). No dates are promised. Behavior statements come from source reading and
small synthetic experiments, not real clinical data. Statements marked
"unconfirmed" rest on recollection or secondary sources and must be checked against
the primary source (the DICOM Standard, regulations, vendor documentation) before
anyone relies on them.

## Delivered in releases

- Standalone macOS app (arm64, macOS 27+) with a bundled Python runtime and a Python engine for MR, CT and RTSTRUCT batches; see the [README](../README.md) and [data handling](DATA-HANDLING.md).
- Pre-publication self-audit, staged-file header audit, structured audit coverage in reports, strict DICOM-only staging inventories, descriptor-pinned input reads, default-off MRI JSON sidecar cleaning.
- Interruption and publication recovery, bounded recovery messages, guarded atomic publication.
- Receipt-driven release tooling with resumable publication, preflight checks and publication-safety gates.
- In Preview 37: dictionary-VR clearing of identity-bearing elements (policy 2.0-build6), `--explain`, `--verify-output`, an engine-interface reference with contract tests, a documented output-permission contract, a synthetic benchmark, a canary retention survey with policy-table lint tests, and manual-only test and lint scripts. See [Maintenance](MAINTENANCE.md).

## Delivered in version 2.1

- One app: the Lumen 2.1.3 window with every feature of the previews. It needs macOS 27.

## Delivered in Preview 46

Engine policy 2.0-build15. Details are in [data handling](DATA-HANDLING.md).

- Rigid and deformable [registrations](DATA-HANDLING.md#registrations) are accepted. Their import into planning systems has not been tested.
- Optional [kept time intervals](DATA-HANDLING.md#keeping-time-intervals), off by default. Registrations keep only the study date and time when dates are moved. No conformance with an option of DICOM PS3.15 is claimed.
- Optional private [project key](DATA-HANDLING.md#adding-patients-and-later-scans), off by default, so that later batches get the same new UIDs for patient folder numbers spelled the same way.
- The check, the end of the run and the report count the images of dynamic series that are left without a usable time step.
- More forms of names and dates are replaced in kept labels, such as initials and months joined to words. `O-MAR` and `Smart MAR` followed by a year are kept.
- ContentLabel is written as `REMOVED` everywhere, and DeviceSerialNumber in enhanced MR and CT files, MR spectroscopy and deformable registrations. AnatomicalOrientationType `BIPED` or `QUADRUPED` stays.
- Unused bits above the stored bits of uncompressed images are cleared where the header can be relied on. Surplus data behind YBR_FULL_422 images is cut off. Pixel padding and smallest or largest pixel values with a binary or sequence representation are written empty.
- Study, series and instance UIDs with leading zeros in a component are accepted. Sequences nested deeper than 64 levels are refused as unreadable.
- Finder aliases in a patient folder stop the batch. A DICOM data set without a file header has a message of its own. Unreadable files are named with their place.
- Names under one patient ID that differ only in capitals, or in empty components or blanks, no longer stop a batch. Messages about folders, duplicates and folder names are clearer, and more recorded numbers are hidden in them.
- JSON sidecars: those of a modality other than MR are left out and counted. SeriesNumber and more acquisition fields are kept (sidecar policy 1.3.0, catalog 2026-12-31.2).
- `--verify-output` checks cleaned JSON sidecars and what registrations refer to.
- `--list-labels` names up to 20 patient folders for each label and sends long lists in parts. `--summary` gives a readable account of a batch.
- A run says if its staging folder cannot be found any more, for example after the output folder was renamed.
- In the app: the two options above, Save Summary, the folders of each kept label, a mark and Copy Numbers for folders whose files record their number, the time left in the current step, a question before quitting a run that matches the Cancel question, and clearer notes after a cancelled or interrupted run. See [Choices and label review](APP-CHOICES.md).

## Delivered in Preview 45

- Engine policy 2.0-build14: a JSON sidecar whose patient name does not fit the images of its folder stops the batch, however the name is spelled. See [JSON sidecars and their patient](DATA-HANDLING.md#json-sidecars-and-their-patient).

## Delivered in Preview 44

Engine policy 2.0-build13. Details are in [data handling](DATA-HANDLING.md).

- Screen captures and dose or protocol pages stop the batch and can be left out on request, like annotated images.
- A patient folder whose number its files record, as an ID, accession or similar number or date of five or more digits, needs confirmation: the app asks, and the command line needs `--accept-record-number`.
- Siemens mosaics keep their number of slices, (0019,xx0A). DICOM PS3.15 Table E.3.10-1 does not list it. Mosaics that lose the number are counted.
- MR and CT files without an image are left out and counted with raw data.
- RLE images are searched for data beside the image. A file in a compressed format that cannot be searched stops the batch.
- Ages above 89 years are replaced in kept labels. A bare `90Y` stays, because it is also an isotope.
- Lost diffusion values are also counted for United Imaging and for Siemens files that hold them only in the CSA header.
- Output files of a series are numbered in the order of InstanceNumber.
- With sidecar cleaning on, JSON sidecars are read for the names, numbers and dates that labels must not hold, must belong to the patient of their folder, and stop the batch if they are only in iCloud. Negative SliceTiming and orientation values slightly beyond 1 are accepted.
- Folders and files that macOS and Windows add are passed over. A message about other items at the top of the batch folder counts them and says how many are hidden.
- A cancelled check or run is not reported as damage. A run can require the files of an earlier check (`--expect-folder`).
- In the app: a run asks before it is cancelled, an engine that does not stop can be ended, a run that ends without a result says what is left, and warnings about incomplete output stay until they are dismissed. See [Choices and label review](APP-CHOICES.md).

## Delivered in Preview 43

- Engine policy 2.0-build12: the private diffusion values of Siemens, GE and Philips that DICOM PS3.15 Table E.3.10-1 lists as safe are kept. See [diffusion values](DATA-HANDLING.md#diffusion-values).

## Delivered in Preview 42

Engine policy 2.0-build11. Details are in [data handling](DATA-HANDLING.md).

- Text in another character set than the file declares is read, so names in it are found and labels stay readable.
- Comments and application data in JPEG and JPEG 2000 images, and surplus bytes of uncompressed images, are removed.
- The app and the report say for how many images diffusion values are lost with the private attributes.
- Output can be written to drives formatted as exFAT or FAT32.
- Files with the same instance UID are compared before they are called copies.
- Empty files, files of zeros and iCloud placeholders that could be images stop the batch.
- UIDs that DICOM itself defines are kept, and AcquisitionContextSequence stays without its items.
- JSON sidecars: several joined codes are accepted, unlisted codes of three fields are dropped instead of stopping the batch, and sidecars of CT images are left out.
- `--verify-output` passes over what macOS adds to folders, and rejects a file that holds an element twice.
- The app asks before it quits during a run, keeps its window open and the Mac awake until the run ends, and no longer reports a very early cancellation as an uncertain result.

## Delivered in Preview 41

- Engine policy 2.0-build10: raw data files are always left out and counted in the app and the report, also if they lie in the series of images. See [Leaving files out](DATA-HANDLING.md#leaving-files-out).

## Delivered in Preview 40

- Engine policy 2.0-build9: the scale intercept and slope of Philips MR files are kept, also in multi-frame files. See [Philips MR scale values](DATA-HANDLING.md#philips-mr-scale-values).
- Numbers stored as UN (unknown) in big endian files are read in the right byte order. Before, they came out as wrong numbers.

## Delivered in Preview 39

- Engine policy 2.0-build8: one series in two patient folders, and any file that refers to a file in another patient folder, stop the batch. Each patient folder has its own new UIDs, also for equipment and for objects that are not in the batch. Output verification rejects an output in which two patient folders have such a UID in common.

## Delivered in Preview 38

Engine policy 2.0-build7. Details are in [data handling](DATA-HANDLING.md).

- Short text is kept only for listed attributes; UC values outside that list and retired order-number attributes are cleared.
- Names, numbers and dates that a patient's files record are replaced with `X` in that patient's kept labels.
- Binary values are removed unless they are image, lookup-table, spectroscopy or field-outline data.
- Unknown public attributes and stray command, file-meta and directory elements inside a dataset are removed.
- The dictionary meaning of an attribute governs; a wrong declared VR cannot protect a value.
- Patient ages above 89 years are written as `090Y`.
- Output markers state what was done to the metadata; inherited method code sequences are removed.
- The self-audit judges output against the lists of what may stay, and a test compares the cleaner with a transcription of DICOM PS3.15 Table E.1-1.
- `--verify-output` checks image references only.
- The scan reads the whole batch before it stops. One message counts the files it cannot accept by problem and names up to three locations for each. Files that end early or hold too little image data are caught. DICOMDIR files are left out inside a patient folder and explained at the batch root.
- RT Dose and RT Plan are accepted, by exact object class. Numbers, geometry and links are kept; typed text is emptied or gets a fixed value.
- Files of unsupported types, annotated images and whole patient folders can be left out on request. The report counts what was left out and which images the structure sets refer to.
- `--list-labels` lists the text kept in an output, for review.
- The app offers these choices, shows problem places in the Finder and lists the kept labels after a run. See [Choices and label review](APP-CHOICES.md).
- `scripts/run_app_tests.sh` runs the checks of the app's model and views by one command.

## Awaiting a decision

Each item is a question about what the tool should accept or assert. Several would
narrow accepted input or change output, so each needs an explicit decision, tests
and a policy-version bump before implementation.

- **Extensionless file detection.** Files without a preamble or extension are probed and silently excluded if no key UID is found, so excluded files can include undetected DICOM. Options: keep and document, add reason counters, or a shallow magic-byte check (which would lose preamble-less implicit-VR files).
- **Parser and resource limits.** The DICOM path has no bound on file size, element length, header count, batch size or time per file. Synthetic measurements showed memory near 64 times file size for a decimal-string-heavy structure set. Starting values would need real-world maxima.
- **Further modalities.** Whether existing types are also admitted by exact object class instead of the Modality string; and segmentation, RT image and treatment records, PET, and in what order.
- **Public claims.** Which claims (conformance, comparisons with other tools, data-sharing guidance) to make, if any.
- **Burned-in text.** Header-only advisory triage versus on-device OCR screening. A zero advisory count could reassure falsely, and recognized text must never be stored.
- **Private tags.** Two Philips MR scale values and the listed diffusion values of Siemens, GE and Philips and the slice count of Siemens mosaics are kept, and all other private tags are removed. Whether more values of the safe list in DICOM PS3.15 Table E.3.10-1 should stay is open, as is whether the diffusion directions of GE and Philips, which that list lacks, should be written to the public attributes.
- **Sandboxing and local-only enforcement.** Whether "no network" should be enforced by the operating system (entitlement assertion in preflight, allowlisted worker environment, path-free copied diagnostics, an App Sandbox prototype). Sandboxing may break exclusive-rename publication and external-volume access (untested).
- **Overlays.** Whether to remove overlays instead of stopping the batch.
- **List of left-out files.** Whether to give the user, for their own records, a list of the left-out files with their real names.
- **Checksum file.** Whether to write a checksum file with the output and check the output against it later in the app.

## Deferred engineering

Not started.

- **Golden-output tests of whole outputs**, as groundwork for equivalence evidence. New UIDs are deterministic only with a project key, and only single derived values are fixed in tests.
- **Hot-path performance work** (raw pass-through of bulk numeric strings, relaxed parser validation, patient-sharded parallel processing). Deferred behind parser limits and equivalence tests; each could change accept/reject behavior. See [Performance](PERFORMANCE.md).
- **Restructuring of the native source**, which is one large file.

## Release hygiene

- Pin GitHub Actions in the manual workflow to commit SHAs. The workflow is manual-only with read-only permissions today.
- Other supply-chain items awaiting a decision: runtime re-pin with precompiled bytecode, recording a SHA-256 at finalize, immutable releases, a dedicated offline signing key for tags and checksums, a Python version matrix after 3.10 end of life, an SBOM and advisory register. Platform and service behavior behind these is unconfirmed.

## Known limits of `--verify-output`

- Not an independent conformance check: it reuses the engine's own audit.
- Of references, only the images that structure sets refer to and what registrations refer to are counted. Missing ones are accepted in exactly the number the report states, so a report that was edited together with the files is not noticed. Other references are not resolved.
- By how much dates were moved cannot be checked without the source.
- Output made with an earlier policy version does not verify; use the engine that made it.
- No per-file digests are stored in the report, so an edit that stays audit-clean is detected only by comparing a `tree_sha256` recorded from an earlier run.
- It always states `source_uid_check: not_performed` and `label_name_check: not_performed`; leaked source UIDs, and names in labels, can only be found with the source.
- A change that leaves a cleaned JSON sidecar as the engine could have written it is noticed only by comparing `tree_sha256`.

## How decisions are made

Policy changes are batched into one policy-version bump per release (see
[Maintenance](MAINTENANCE.md)). A decision needs the primary-source check noted
above, a synthetic test for each new accept, reject or clear behavior, and a
statement of whether it narrows accepted input.
