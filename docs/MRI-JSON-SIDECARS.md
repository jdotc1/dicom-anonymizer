# MRI JSON sidecars

## Scope

The session-only **Clean JSON sidecars** option defaults off. Changing it while idle invalidates the previous ready state and rescans the selected batch. It is disabled while busy. The existing numeric-patient-folder DICOM workflow remains required; JSON-only and NIfTI-only inputs are not supported.

When enabled, the engine discovers `.json` companions under numeric patient folders, rejects malformed or unsafe selected JSON before staging, and writes cleaned copies under `<patient>/Sidecars/Sidecar_000001.json`. The original filename/path mapping is deliberately not published. Part 10 DICOM files named `.json` and genuine AppleDouble companions are excluded from sidecar selection. Source files are never rewritten.

The `mri-physical-v1` policy (1.3.0, catalog 2026-12-31.2; Preview 43 has 1.1.0, catalog 2026-12-30.1) retains only 74 catalogued MRI acquisition/physics fields, with exact numeric tokens, bounded types, ranges and cardinalities. Unknown keys are dropped. Wrong values for the [keys added in 1.3.0](#keys-added-in-130) drop the key. Wrong values for the other known keys reject the batch, and the message names the key and, as far as it can be shown, the file. ScanningSequence, SequenceVariant and ScanOptions can hold several codes, as a list or in one text joined by a backslash or an underscore. If one of their codes is not listed, the key is dropped, because makers also use codes of their own. SliceTiming values can be negative, and the values of ImageOrientationPatientDICOM can lie between -1.01 and 1.01. A sidecar whose `Modality` is a text other than `MR`, such as CT or PT, is left out and counted; what it says about the patient is still used. A `Modality` that is not a text rejects the batch. A sidecar that exists only as an iCloud placeholder stops the batch; download it first. A sidecar that cannot be parsed stops the batch with a fixed message. The machine-readable catalog is `engine/policy/mri-physical-v1.json`; executable rules are in `engine/sidecar_deid.py`.

Patient/site/device identifiers, dates, UIDs, paths and arbitrary free text are omitted from cleaned JSON. This JSON policy intentionally differs from the unchanged DICOM retention policy: DICOM sequence/ROI labels remain governed by that existing policy.

### Keys added in 1.3.0

These are numbers, flags and listed words. A value outside the rule in the catalog drops the key.

- Series: `SeriesNumber` (0 to 2147483647), which the DICOM output keeps too. It is the only key here that links a sidecar to images. Scanner maker, model and software version are omitted.
- Timing: `EchoTime1`, `EchoTime2`, `LabelingDuration`, `BolusCutOffDelayTime`, `BackgroundSuppressionPulseTime`, `VendorReportedEchoSpacing`.
- Perfusion: `BolusCutOffFlag`, `BackgroundSuppression`, `BackgroundSuppressionNumberPulses`, `M0Type` (Separate, Included, Estimate or Absent), `M0Estimate`.
- Field maps and phase images: `Units` (Hz, rad/s, T, rad or arbitrary).
- Encoding: `PhaseEncodingAxis`, `PartialFourierDirection`, `WaterFatShift`, `BandwidthPerPixelPhaseEncode`, `PhaseEncodingSteps`, `PhaseEncodingStepsNoPartialFourier`, `PhaseEncodingStepsOutOfPlane`, `FrequencyEncodingSteps`, `BaseResolution`, `RefLinesPE`, `PercentPhaseFOV`, `PercentSampling`, `PhaseResolution`, `PhaseOversampling`.
- Other acquisition: `ParallelReductionFactorOutOfPlane`, `CompressedSensingFactor`, `MTState`.

## Patient check

What the sidecars say about the patient (names, IDs, accession and study numbers, dates, age and staff names) is used to hide the same text in the DICOM labels of that patient folder and in messages. It also counts for [folder numbers that the files record](ENGINE-INTERFACE.md#flags). None of it is written to the cleaned JSON.

A sidecar must belong to the patient folder it is in. The surest sign decides. If its series UID, study UID or patient ID is found in the images, taken in that order, the batch stops when the images that have it are not in the sidecar's folder. Otherwise the batch stops if its patient ID is neither an ID of the folder's images nor the folder number, where those images have an ID other than the folder number. In all other cases the patient name decides:

- Two names fit if they differ only in the order of the words, accents, case, signs, titles, words written together, missing words, or initials beside at least one whole word. Names in several scripts, such as Latin letters and Chinese characters, must fit in each script that both have.
- The batch stops if the name fits the images of another folder better than those of its own. The same words fit best.
- It stops if the name does not fit the images of its own folder. A birth name or other name that those images record fits too. A name that is misspelled, or has changed since, therefore stops the batch; move the sidecar out if it cannot be corrected.
- If the images of its folder do not name their patient (no name, the folder number, or words such as `Anonymous`), the batch stops if the name fits that of another folder or differs from it only by a few letters.

A sidecar cannot be checked this way if it has no UID, ID or name that says anything about its patient, if its name fits two folders equally well (such as a family name alone), or if the images of its folder do not name their patient and its name is not that of another folder, or nearly so.

## Integration

- Lazy sidecar import and explicit `--clean-json-sidecars` CLI flag; disabled mode does not scan or clean sidecars and has no sidecar events or report summary. It still seals the staged DICOM inventory with the same check before publication.
- Scan validates and estimates cleaned bytes from the same bounded read. Disk-space budgeting adds sidecar allocation, directories/entries and report allowance, retaining the existing reserve and uncertainty warning.
- Discovery walk errors fail closed; discovery, cleaning, audit and final sealing cooperate with cancellation.
- All output shares existing owned staging, cleanup and exclusive atomic publication. Destination errors preserve existing space/permissions/location recovery classifications.
- DICOM writing → sidecar cleaning → DICOM audit → mandatory sidecar audit → report/inventory sealing → existing publication boundary.
- Sidecar audit checks content and expected size/digest. Final seal rejects unexpected/missing/symlink entries and rechecks sidecar integrity before publication. Operational per-output digests are part of the new audit, not repeated provenance checks of accepted inputs.
- `--verify-output` checks the sidecars of a published output: names and numbers, their count and policy against the report, and that cleaning each file again drops nothing and leaves its bytes as they are. Another accepted value passes this and changes only `tree_sha256`.
- Sidecar progress events carry only counts, and reports add policy identity and aggregate counts, without source names/paths, dropped values or raw digests. An `error` event about a sidecar can name its location inside the batch, with parts that may identify the patient hidden.
- Native models validate monotonic counts and phase order; sidecar audit must finish before finalization. The native interface retains its existing style.

## Evidence and limits

Checked with synthetic data only:

- The field policy, parser, number handling and resource limits have their own tests.
- 17 engine checks cover the work with DICOM input, recovery, mixed DICOM/JSON
  batches and the sealing of the output.
- 11 model checks cover the default (off), the state for one session, command-line
  arguments, counts, phases, cancellation, errors and reset.
- Four checks cover the patient folders of batches with sidecars.

It has not been checked with real data.

This cleans JSON metadata only. It does not copy or anonymize NIfTI voxels, image text/faces or other companion formats. Technical values and numeric patient pseudonyms can remain linkable. Generated filenames lose BIDS/source acquisition linkage; outputs need review before sharing. This is not certified anonymization or DICOM confidentiality-profile conformance.
