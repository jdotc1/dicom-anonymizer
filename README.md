# DICOM Anonymizer

**Project status: active development.** The latest download is
[DICOM Anonymizer 2.1 (app build 51)](https://github.com/jdotc1/dicom-anonymizer/releases/tag/v2.1.0),
with engine policy 2.0-build15. Open decisions and deferred work are listed in the [roadmap](docs/ROADMAP.md);
how to test and release is in [Maintenance](docs/MAINTENANCE.md); every document is
indexed in the [documentation index](docs/README.md).

**Local DICOM metadata pseudonymization for imaging-data privacy.**

DICOM Anonymizer combines a Python engine with a native macOS interface for
preparing pseudonymized batches of MR, CT and radiotherapy files. It replaces patient
identity fields with numeric folder pseudonyms and consistently remaps
patient-specific UIDs and nested references. Processing runs locally, keeps
source files read-only, and rereads staged output for self-audit before
publishing a new batch.

Use it when a research workflow calls for numeric patient pseudonyms and
consistent references across a batch. Its metadata policy preserves image
pixels and contour geometry; retained content still requires review before
sharing.

**[Download the macOS app](https://github.com/jdotc1/dicom-anonymizer/releases)** ·
**[Try the Python engine](#try-it-with-synthetic-data)** ·
**[Data-handling policy](docs/DATA-HANDLING.md)** ·
**[Report an issue](https://github.com/jdotc1/dicom-anonymizer/issues)**

The standalone app targets **Apple silicon and macOS 27+** and includes
Python and pydicom. The Python engine is also available separately. Project
source is [MIT-licensed](LICENSE).

## Visual workflow

The app creates a new audited output tree; original DICOM files remain unchanged.

```mermaid
flowchart TB
  A["DICOM batch"] --> B["Validate batch"]
  B --> C["Pseudonymize"]
  C --> D["Remap UIDs"]
  B --> E["Optional JSON"]
  D --> F["Audit output"]
  E --> F
  F --> G["Publish report"]
```

> **Metadata pseudonymization has limits.** Numeric folder identifiers remain in
> PatientName and PatientID and can remain linkable. Pixels, contours, selected
> short text labels, coded strings, and demographic attributes are retained. The tool does not redact
> image text or faces and does not guarantee irreversible anonymity, certified
> DICOM confidentiality-profile conformance, or complete IOD validation. Review
> [retained content](#what-changes-and-what-remains) before sharing output.

**Current download: [DICOM Anonymizer 2.1 (app build 51)](https://github.com/jdotc1/dicom-anonymizer/releases/tag/v2.1.0)** (tag `v2.1.0`). Signed and notarized macOS arm64 app.

Version 2.1 has a new window, built with [Lumen](https://github.com/jdotc1/Lumen) 2.1.3, in light and
dark. It needs macOS 27. It has every feature of the previews and the same data-handling rules
(engine policy 2.0-build15) as Preview 46, among them:

- **Registrations.** Spatial Registration and Deformable Spatial Registration files are
  [accepted](docs/DATA-HANDLING.md#registrations). Their import into planning systems has not been
  tested.
- **[Keep time intervals](docs/DATA-HANDLING.md#keeping-time-intervals)** (`--keep-intervals`), off by
  default. Listed dates of each patient folder move by a secret number of days, so the days between
  examinations stay. One real date that somebody knows reveals all dates of that patient.
- **[Project key](docs/DATA-HANDLING.md#adding-patients-and-later-scans)** (`--create-project-key`,
  `--project-key`), off by default. Later batches made with the same key get the same new UIDs, if each
  patient keeps the same folder number, spelled the same way (`7` and `007` differ). Keep the key
  private and backed up, never with the output: whoever has it and the original UIDs can find out which
  output file comes from which original.
- **Lost time steps.** The check, the end of a run and the report
  [count the images](docs/DATA-HANDLING.md#time-steps-of-dynamic-series) of dynamic series that are
  left without a usable time step.
- **Label review.** It shows the patient folders in which each label occurs, and a long list arrives
  in parts.
- **Summary.** Save Summary… in the app, or `--summary`, gives a readable account of a batch: counts
  and rules, without paths, folder numbers or label text.
- **Output check.** `--verify-output` also checks cleaned JSON sidecars and counts again what
  registrations refer to.
- More corrections are listed in the [roadmap](docs/ROADMAP.md#delivered-in-preview-46).

What came with Preview 45 (build 49):

- With sidecar cleaning on, a [sidecar of another patient](docs/DATA-HANDLING.md#json-sidecars-and-their-patient) stops the batch however its patient name is spelled, also if its UIDs and patient ID are unknown. A misspelled or changed name in the right folder then stops it too.

What came with Preview 44 (build 48):

- [Screen captures and dose or protocol pages](docs/DATA-HANDLING.md#leaving-files-out) stop the batch, because their picture can show the name of the patient. They can be left out on request.
- If a patient folder has a real record number that [its files record](docs/DATA-HANDLING.md#folder-numbers-that-the-files-record), the app asks before it writes that number to the output.
- Siemens mosaic images keep their [number of slices](docs/DATA-HANDLING.md#siemens-mosaic-slice-count), so that they can be converted.
- MR and CT files without an image are left out and counted. Images of a series are written in the order of their InstanceNumber.
- [Ages above 89 years](docs/DATA-HANDLING.md#patient-age) are replaced in labels, and RLE images are searched for data beside the image.
- With sidecar cleaning on, names, numbers and dates in JSON sidecars are hidden in labels too, and a [sidecar of another patient](docs/DATA-HANDLING.md#json-sidecars-and-their-patient) stops the batch.
- Cancelling is no longer reported as damaged input. If a run ends without a result, the app says what is left. A run stops if the files changed after the check.

What came with Preview 43 (build 47):

- The [diffusion values](docs/DATA-HANDLING.md#diffusion-values) that Siemens, GE and Philips scanners store in private attributes are kept, if DICOM lists them as safe: b-values, and for Siemens the direction and b-matrix. The private directions of GE and Philips are not on that list and are still removed.
- The app and the report also count images whose b-value is public and whose direction is lost because it is private.

What came with Preview 42 (build 46):

- Names are also found in kept labels if a file does not declare its [character set](docs/DATA-HANDLING.md#character-sets), declares a wrong one, or has damaged characters.
- [Comments in JPEG and JPEG 2000 images](docs/DATA-HANDLING.md#comments-in-image-data) and surplus bytes after uncompressed images are removed. The picture stays the same.
- The app and the report say for how many images [diffusion values](docs/DATA-HANDLING.md#what-differs-in-preview-42) are lost, because the scanner stores them only in private attributes.
- Output can be written to drives formatted as exFAT or FAT32.
- Files with the same instance UID are compared before they are called copies. Earlier versions could advise to delete a file that was different.
- Empty files, files of zeros and files that are still in iCloud stop the batch if they could be images.
- An image that holds more frames than it declares stops the batch.
- The app asks before it quits during a run, and keeps the Mac awake until the run ends.

**Look again at labels in output of earlier versions** if names in your files have letters such as ü, é or ß, or are in another script. If a file did not declare its character set, a name could stay in a kept label such as the series description.

What came with Preview 41 (build 45):

- [Raw data files](docs/DATA-HANDLING.md#leaving-files-out), which some scanners export with the images, are always left out and counted. Before, they were written almost empty or stopped the batch. A patient folder with nothing but raw data files stops the batch.

What came with Preview 40 (build 44):

- The [scale intercept and slope of Philips MR files](docs/DATA-HANDLING.md#philips-mr-scale-values) are kept, also in multi-frame files. Without the slope, signal intensities of two scans cannot be compared.
- In big endian files, numbers of up to 64 KB that are stored as UN (unknown) are read correctly. Earlier versions write them as wrong numbers without a message. This file type is retired and rare.

What came with Preview 39 (build 43):

- [Any link between two patient folders](docs/DATA-HANDLING.md#uids-and-references) stops the batch: one series in both, or any file that refers to a file, series or study in the other. The message names the folders and files. Preview 38 checks this only for structure sets that refer to images.
- Each patient folder has its own new UIDs. In output of earlier versions, two patients whose files name the same scanner or the same missing object have the same new UID for it.
- `--verify-output` rejects an output in which two patient folders have such a UID in common.

**Update from Preview 37 or earlier if you use structure sets.** In files with an explicit VR encoding, Preview 37 removes number lists over 64 KB without a message. In a structure set this can be a contour with a few thousand points. Later versions keep them. Compare the contours of structure sets that you processed with Preview 37.

What came with Preview 38 (build 42):

- RT Dose and RT Plan are accepted, with [what a plan loses](docs/DATA-HANDLING.md#rt-dose-and-rt-plan) described.
- Short text is kept only for [55 listed attributes](docs/DATA-HANDLING.md#short-text), and binary values only for image, lookup-table, spectroscopy and field-outline data.
- Names, numbers and dates that a patient's files record are replaced with `X` where someone typed them into [a kept label](docs/DATA-HANDLING.md#names-numbers-and-dates-in-labels), such as a series description or structure name.
- Public attributes unknown to the DICOM dictionary are removed, and a wrong VR in a file cannot protect a value.
- The scan reads the whole batch before it stops. One message counts the files it cannot accept by problem and names up to three locations for each. Files that end early or hold too little image data are caught.
- Files of unsupported types, annotated images and whole patient folders can be [left out on request](docs/DATA-HANDLING.md#leaving-files-out), so that they do not stop the batch. The report states what was left out and how many images of a structure set are missing.
- The text kept in an output can be listed for review with `--list-labels`.
- The app offers these choices: patient folders can be unticked, a stopped check offers to leave out what cannot be processed, problem places can be shown in the Finder, and the kept labels can be reviewed after a run. See [choices and label review](docs/APP-CHOICES.md).
- A structure set that refers to images in another patient folder stops the batch, and folder conflicts can be left out as a whole.
- Number lists over 64 KB, such as very detailed contours, are kept in every encoding.
- Patient ages above 89 years are written as `090Y`.
- Output markers change: the method text names the policy version, LongitudinalTemporalInformationModified `REMOVED` is added, inherited method code sequences are removed, and the audit requires all three markers.
- `--verify-output` checks image references only. Output made with earlier versions does not verify with this one.

The engine also has command-line modes that the app does not show, such as `--explain` and `--verify-output`. See the [engine interface reference](docs/ENGINE-INTERFACE.md) and the [engine guide](engine/README.md). What was tried and what was not is under [what has been checked](#what-has-been-checked).

## The batch workflow

Arrange the input as a batch folder whose immediate child folders are numeric
patient pseudonyms, such as `00001` and `00002`. Each identifier may be up to 64
characters, and its exact spelling—including leading zeros—becomes the output
folder name and both PatientName and PatientID. Do not name folders with real
record numbers. A folder number of five or more digits that the files
[also record](docs/DATA-HANDLING.md#folder-numbers-that-the-files-record), such
as a patient ID, needs confirmation.

1. **Scan the batch.** The engine checks supported inputs and cross-file identity
   and reference constraints. If files cannot be accepted, one message counts
   them by problem and names up to three locations for each.
2. **Process into a new destination.** Internal filenames are generated
   independently of source names; patient-specific UIDs and nested references
   are consistently remapped within each patient.
3. **Review the report and retained content.** Staged files are reread and
   self-audited before atomic publication. The completed batch includes
   `anonymization-report.json` with pseudonyms, aggregate counts, software/policy
   versions, and audit status, without an original-identity mapping.

Supported are **MR, CT, RTSTRUCT, RT Dose and RT Plan**, and on `main` also rigid and deformable
[registrations](docs/DATA-HANDLING.md#registrations), but not RT Ion Plan. Conflicting patient identities, a study split
across patient folders, patient-relative frame-of-reference UIDs shared across
patient folders, or a structure set that refers to images in another patient folder
stop the batch. Since Preview 39 it also stops if one series is in two patient
folders, or if any file refers to a file in another patient folder. Repeated references within one patient remain allowed. These checks
do not establish complete validity of every object.

MR and CT files without an image are
[left out](docs/DATA-HANDLING.md#leaving-files-out). Screen captures and dose or
protocol pages stop the batch unless they are left out on request. So does image
compression that [cannot be searched](docs/DATA-HANDLING.md#comments-in-image-data);
there only the patient folder can be left out.

## Download and install the macOS app

1. Open [Releases](https://github.com/jdotc1/dicom-anonymizer/releases) and download
   the standalone macOS arm64 ZIP.
2. Expand it and copy **DICOM Anonymizer 2.1.app** to Applications.
3. Open the app, choose the input batch and an output location, inspect the scan
   summary, and process the batch.

The [2.1 release](https://github.com/jdotc1/dicom-anonymizer/releases/tag/v2.1.0)
is app version 2.1, build 51. Its app is Developer ID signed and Apple notarized,
with a stapled ticket. It includes **CPython 3.13.16 and pydicom 3.0.2** and uses
its bundled interpreter wherever the app is moved. No Homebrew, separate Python
installation, launch-time runtime download, or package installation is needed.

The app was tried on Apple silicon with macOS 27.4. Other versions of macOS 27
were not exercised.

### Recover from a problem

Preview 7 keeps long recovery messages scrollable while the affected path and
recovery actions remain visible. Blocking problems hide stale completion details;
report warnings preserve the completed result. The recovery behaviors:

| Problem | App behavior |
| --- | --- |
| Rejected or inaccessible input | With a batch loaded or another message open, the item is not taken and nothing changes: a note says so, and an earlier ready batch stays ready. Otherwise the app shows the problem; choose a valid folder. A drop of several items is not taken: the app says to drop one folder (Preview 45 ignores it without a note). Any drop during a check or run is ignored. |
| Invalid or disconnected output location | Offers Choose Location. A valid replacement preserves the scanned batch without rescanning. Directory-existence validation does not guarantee write permission. |
| Missing or unopenable report | Keeps the completed-batch summary. Reveal Output locates the result; Dismiss returns to the completed state. |
| Cancellation or pending error | Until the worker has stopped, folders cannot be changed and no check or run can start. After a cancellation, ignores late progress and disables repeated cancellation. |

See [error recovery](docs/ERROR-RECOVERY.md) and [recovery in compact
windows](docs/RECOVERY-PRESENTATION-PARITY.md) for details.

## Try it with synthetic data

The engine requires **Python 3.10+ and pydicom 3.0.2**. Installing the dependency
needs access to a package source; processing has no upload or network feature.

```sh
git clone https://github.com/jdotc1/dicom-anonymizer.git
cd dicom-anonymizer
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python examples/generate_batch.py --destination .synthetic/input
python engine/engine.py --source .synthetic/input --scan
python engine/engine.py --source .synthetic/input --destination .synthetic/output
```

The generator reads no patient files. It creates two fictional patients and six
small MR/CT/RTSTRUCT objects, demonstrating metadata and references rather than
clinical images or complete IOD validation fixtures. Both the generator and
processing destination refuse an existing destination; choose a new path for
another run.

Expected output has `00001` and `00002`, three DICOM files per patient, and
`anonymization-report.json`. Inspect the report's aggregate counts and self-audit
status. The CLI emits JSON-line events; see the
[engine interface reference](docs/ENGINE-INTERFACE.md) and [engine guide](engine/README.md).

## What changes and what remains

This table describes version 2.1 and Preview 46 (engine policy 2.0-build15). For output made with earlier
versions, see what differs in
[Preview 45](docs/DATA-HANDLING.md#what-differs-in-preview-45),
[Preview 44](docs/DATA-HANDLING.md#what-differs-in-preview-44),
[Preview 43](docs/DATA-HANDLING.md#what-differs-in-preview-43),
[Preview 42](docs/DATA-HANDLING.md#what-differs-in-preview-42),
[Preview 41](docs/DATA-HANDLING.md#what-differs-in-preview-41),
[Preview 40](docs/DATA-HANDLING.md#what-differs-in-preview-40),
[Preview 39](docs/DATA-HANDLING.md#what-differs-in-preview-39),
[Preview 38](docs/DATA-HANDLING.md#what-differs-in-preview-38)
and [Preview 37](docs/DATA-HANDLING.md#what-differs-in-preview-37).

| Content | Policy |
| --- | --- |
| PatientName and PatientID | Replaced recursively with the exact numeric patient-folder identifier. |
| Patient-specific UIDs and nested references | Consistently remapped within each patient folder, and different in every folder. SOP-class, transfer-syntax, and listed structural/coding identifiers remain. |
| Private tags (all but the [Philips MR scale values](docs/DATA-HANDLING.md#philips-mr-scale-values), listed [diffusion values](docs/DATA-HANDLING.md#diffusion-values) and the [slice count of Siemens mosaics](docs/DATA-HANDLING.md#siemens-mosaic-slice-count)), unknown or uninterpreted public elements, dates/times, free text, and known identifying fields | Removed or cleared; retired curve groups are removed. Required type-2 fields may remain present with empty values. |
| Short text (LO, SH, UC) | Kept only for [55 listed attributes](docs/DATA-HANDLING.md#short-text), such as series, protocol, equipment and ROI labels and coded entries. In labels, [names, numbers and dates that the patient's files record](docs/DATA-HANDLING.md#names-numbers-and-dates-in-labels) become `X`, and so do [ages above 89 years](docs/DATA-HANDLING.md#patient-age) written in the usual ways. Other local names stay and can identify people or institutions. |
| Binary values | Kept only for image, lookup-table, spectroscopy and field-outline data. |
| PatientSex, PatientAge, PatientSize, and PatientWeight | Retained; ages above 89 years become `090Y`. These can remain identifying in combination with other information. |
| Image pixels, contour geometry, dose and plan values, public quantitative measurements, coded strings | Retained. Visual identifiers and facial anatomy are not removed. |
| File metadata and preamble | Rebuilt and synchronized; preambles are zeroed. |
| De-identification markers | Written to every output file; they describe the metadata, not the image content. |

Removing private tags can remove vendor-specific quantitative information. Up to Preview 39
this includes the Philips MR scale values, without which signal cannot be compared between scans,
up to Preview 42 all private diffusion values,
and up to Preview 43 the slice count of Siemens mosaics;
clearing dates removes temporal information, unless you use the
[time intervals option](docs/DATA-HANDLING.md#keeping-time-intervals) on `main`. An absent burned-in annotation flag
does not establish that pixels contain no identifying content.

For RTSTRUCT-specific handling, retained labels, reference/geometry limits and
the focused comparison with the Stanford scripts, see
[RTSTRUCT policy and coverage](docs/RTSTRUCT-POLICY-COMPARISON.md).

The independent [staged-file header audit](docs/FILE-HEADER-AUDIT.md) also has
focused source coverage for the writer's existing preamble and file-meta guarantees;
its delivery status and evidence scope are recorded separately.

See [Bounded recovery messages](docs/BOUNDED-RECOVERY-MESSAGES.md) for the
delivered change that limits accumulated notice text while retaining
recovery records and uncertainty from omitted details.

Symbolic links, nonregular patient-file entries, unsupported modalities,
duplicate instance UIDs, invalid required UIDs, declared burned-in annotations,
overlays, screen captures and dose or protocol pages, and image compression that
cannot be searched stop processing. So do malformed DICOM files and files that end early
or hold too little image data; not every malformed-stream or resource-exhaustion
case is covered. Some of these files can be left out on request, as described above.
Non-DICOM sidecars, including recognized AppleDouble companions,
and DICOMDIR files inside patient folders are excluded and counted.
Common atlas-space workflows are not an approved exception to cross-patient
frame-of-reference checks.

A disk-space preflight estimates required capacity. The pre-publication audit
checks each output element, including metadata after Pixel Data, against the
lists of what may stay. For sequences and coded or numeric attributes it shares
removal tables with the cleaner, so it is not a conformance check.
Failures and handled
cancellation remove staging; abrupt process death or power loss can leave hidden
staging. So can an output drive that is detached, or an output parent folder that
is renamed, during a run; only you can remove that folder. The [data-handling policy](docs/DATA-HANDLING.md) is the detailed contract.

## Build the macOS interface from source

The native target is arm64 with macOS 27+. Swift Package Manager fetches Lumen 2.1.3,
pinned in `Package.swift` and `Package.resolved`. Building requires full Xcode, Apple
Swift 6.4 in Swift 6 language mode, and a local Python 3.12+ environment with the
pinned pydicom dependency. Warnings are treated as errors.
[toolchain.sh](toolchain.sh) uses the selected Xcode installation or
`DEVELOPER_DIR`.

```sh
bash build.sh
```

The result is `build/DICOM Anonymizer 2.1.app`, ad-hoc signed for local
development. The first build downloads the pinned standalone Python archive;
unchanged cached archives reuse their digest-bound acquisition receipt. These
are build-time requirements. The resulting app includes the interpreter,
pydicom, runtime licenses, and dependency notices.

The bundle identifier is `io.github.jdotc1.dicom-anonymizer`. Source contains no
Developer ID certificate, notarization credential or signing key. The app icon is
compiled from [assets/AppIcon.icon](assets/AppIcon.md). To build with
already compiled icon resources instead, set `APP_ICON_RESOURCES` to a folder
containing `Assets.car` and `AppIcon.icns`; the build copies them and sets the icon
plist keys before signing. Intel and other operating systems are not claimed as
native-app targets; the Python engine remains available separately.

## Development and acceptance evidence

Unit tests use synthetic temporary data. The optional native integration test
uses only the example generator and a separate preferences identifier, writing
into a new folder under `.synthetic/` that it removes afterwards. It needs the app
that `bash build.sh` makes, so run that first.

```sh
scripts/run_tests.sh            # unit tests with a private temp root
scripts/run_app_tests.sh        # checks of the app's model and views; needs Xcode, opens no window
bash test_drop.sh               # native integration test; run bash build.sh first
scripts/lint.sh                 # optional, non-gating lint counts (--strict to gate)
```

`scripts/run_tests.sh` forwards extra arguments to `python -B -m unittest discover`
(for example `-k sidecar`). Several test modules read `DICOM_TEST_TMPDIR`: if it is
set to an existing directory the runner uses it and never removes it; otherwise the
runner creates a private directory under `${TMPDIR:-/tmp}`, prints it, and removes
only that directory on exit. Set `DICOM_TEST_TIMEOUT_SCALE` (for example `3`) to
stretch subprocess timeouts on a slow machine. Running `python -m unittest discover -s tests`
directly also works when `DICOM_TEST_TMPDIR` is exported first.

### What has been checked

- All tests use synthetic data. Not every preview ran all of them again; parts that did
  not change were not tested twice.
- Version 2.1: the window changed and the engine did not. The checks of the app's model and views
  ran again; the engine tests of Preview 46 were not repeated.
- Preview 46: all tests ran before the release. The engine inside the signed app was run with
  a synthetic batch of MR, CT, contours and registrations: without options, and twice with kept
  time intervals and a project key. The app window was tested with automated checks only.
- Preview 45: all tests ran before the release. Only the engine changed. The engine inside the
  signed app was run with synthetic sidecars that have other spellings of patient names.
- Preview 44: all tests ran before the release, and the app was used once with synthetic data
  that has a screen capture, a file without an image, a Siemens mosaic and a folder number that
  the files record. United Imaging and Siemens files were checked with synthetic data only.
- Preview 43: all tests ran before the release, and the app was used once with synthetic data
  that has private diffusion values: the listed ones stayed, and a lost direction was counted.
  Siemens and GE values were checked with synthetic data only.
- Preview 42: all tests ran before the release, and the app was used once with synthetic data
  that has an undeclared character set, a comment in a JPEG image and private diffusion values.
- Preview 41: all tests ran before the release, and the app was used once with synthetic data
  that has raw data files: they were left out and counted.
- Preview 40: all tests ran before the release, and the app was used once with synthetic data
  that has Philips scale values: they stayed, and the other private values were removed.
- Preview 39: all tests ran before the release, and the app was used once with synthetic data:
  a batch with linked patient folders was stopped, then processed without them.
- Preview 38: all tests ran before the release, and the new controls were used once in the
  app with synthetic data.
- Preview 36 was used once from start to end with synthetic data, and a separate program
  checked its output.
- The bundled Python was checked with other Python installations blocked, and with the
  bundled one missing: the app then reports the error and does not use another Python.
- Not checked: large batches, other macOS versions than the one of each build, and real data.

The engine policy version is separate from the app's release/build number.
Version 2.1 and Preview 46 have **2.0-build15**; Preview 45 had **2.0-build14**.
CI is manual-only, requires explicit acknowledgment, and
has read-only repository permissions.

## Contributing, reporting, and license

Use minimal synthetic examples in [issues](https://github.com/jdotc1/dicom-anonymizer/issues)
and pull requests. Do not post patient files, original filenames, identifiers,
or unredacted logs. Follow [CONTRIBUTING.md](CONTRIBUTING.md); security-sensitive
reports use the private reporting route in [SECURITY.md](SECURITY.md).

Project source is [MIT-licensed](LICENSE). Dependencies retain their own terms. Preserve the complete notices in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) when redistributing them.

## Documentation

The [documentation index](docs/README.md) lists every document by topic. Starting points:

- [Maintenance](docs/MAINTENANCE.md): tests, lint, manual CI, release and policy-change rules.
- [Roadmap](docs/ROADMAP.md): delivered, next, deferred and awaiting decisions.
- Policy: [Data handling](docs/DATA-HANDLING.md), [RTSTRUCT policy](docs/RTSTRUCT-POLICY-COMPARISON.md), [MRI JSON sidecars](docs/MRI-JSON-SIDECARS.md).
- Engine: [Engine interface](docs/ENGINE-INTERFACE.md), [Performance](docs/PERFORMANCE.md), [Canary survey](docs/CANARY-SURVEY.md).
- Recovery and publication: [Interruption recovery](docs/INTERRUPTION-RECOVERY.md), [Resumable publication](docs/RESUMABLE-PUBLICATION.md), [Release automation](docs/RELEASE-AUTOMATION.md).
