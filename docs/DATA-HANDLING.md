# Data handling

This page describes version 2.1 (app build 51) and Preview 46 (app build 50), both with engine policy **2.0-build15**. For output of earlier versions, see [what differs in Preview 45](#what-differs-in-preview-45), [in Preview 44](#what-differs-in-preview-44), [in Preview 43](#what-differs-in-preview-43), [in Preview 42](#what-differs-in-preview-42), [in Preview 41](#what-differs-in-preview-41), [in Preview 40](#what-differs-in-preview-40), [in Preview 39](#what-differs-in-preview-39), [in Preview 38](#what-differs-in-preview-38) and [in Preview 37](#what-differs-in-preview-37).

## Input and identity

The input is one folder containing numeric immediate patient folders. Identifiers are at most 64 characters and are preserved exactly, including leading zeros. PatientName and PatientID are replaced at every nesting level and are always written at the top level. The names inside the output, such as `Series_0001` and `Image_000001.dcm`, take no text from source names. The numbers of the Series folders follow the names of the source folders and files and say nothing about the order in time. Keep each output folder as it is: the folders of two runs have files with the same names, so merging them can replace images. Inside a series, the images are numbered in the order of their InstanceNumber. Images with the same number follow the natural order of folder and file names (`IM2` before `IM10`), and images without a number come last.

MR, CT and RTSTRUCT objects are accepted by their modality label. RT Dose and RT Plan are accepted only as exactly these objects: class RT Dose Storage with modality RTDOSE, and class RT Plan Storage with modality RTPLAN. [Registrations](#registrations) are accepted only as class Spatial Registration Storage or Deformable Spatial Registration Storage with modality REG. All others are unsupported, including RT Ion Plan, RT Image, treatment records, fiducials, segmentation and PET. Some MR and CT files are [left out or stop the batch](#leaving-files-out): files without an image, screen captures and dose or protocol pages.

Symbolic links, Finder aliases, nonregular patient-file entries and duplicate instance UIDs stop the batch. So do unsupported types, invalid required UIDs, declared burned-in annotations, overlays, screen captures and dose or protocol pages, [image compression that cannot be searched](#comments-in-image-data), and damaged or incomplete files. Some of these can be [left out on request](#leaving-files-out).

An alias is recognized by its first bytes, also without a suffix, and is never followed: replace it with the files themselves. Only among what macOS and Windows store on their own is it passed over. Two files with the same instance UID are called copies only if they are identical byte for byte. Otherwise the message says that their content differs, and never advises to delete one of them; of such files, one that cannot be processed can be moved out of the batch. A file is advised for deletion only if it is identical to a file that stays, and a folder is said to hold only copies only if that is true of every file in it.

Non-DICOM sidecars are excluded and counted, including recognized AppleDouble resource companions and DICOMDIR files inside a patient folder. A DICOMDIR file beside the patient folders stops the batch: it marks an exported disc, whose numbered folders are usually not patient numbers. Other items beside the patient folders stop it too, and the message counts them as files, folders and hidden items. If visible folders are among them, it says that each patient folder must be named with that patient's study number, digits only, and counts the folders that are not. If DICOM files then lie directly in the chosen folder, it says that the folder of one patient is not a batch. No name is shown. What macOS and Windows store on their own, such as `.DS_Store`, `.localized` or `Thumbs.db`, is passed over. If the name of a folder beside the patient folders only looks like a number, because of a blank at an end, an invisible character or digits of another script, the message says so. There is no bounded resource envelope for the parser; not every malformed-stream or resource-exhaustion case is covered.

### Files that cannot be accepted

The scan reads every file before it stops, and reports all files it cannot accept in one message: the kind of problem, the number of files, up to three locations for each kind, and what to do. Symbolic links, Finder aliases, unexpected items beside the patient folders and read errors of the disk still stop it at once. The message of a read error names the file or folder, hidden as in other messages. A file with sequences nested more than 64 deep is reported as a file that could not be read.

A data set without the DICOM file header (the 128-byte preamble and the file meta information), as some tools export it, is not accepted. It is not damaged, so it has to be exported again as DICOM files (Part 10).

Locations are given inside the batch. Parts are shown as `…` if they look like a date, a long number or a UID, or if they match a name or number that the files record for the patient, the responsible person, the staff, the institution, the station or the accession, or a number of five or more digits from the study ID, admission ID or medical record locator, or a trial subject ID with four or more digits (four digits alone that end in 00 or 50 do not count). A part of a location that is a piece of such a trial subject ID, three characters or more and not digits alone, is hidden too. A patient folder number is shown. Joined name parts, spellings such as `ue` for `ü`, and numbers with separators match too. Nicknames, initials and misspellings are not recognized, so read a message before you pass it on.

If a file could not be read far enough to know its patient, its name is shown only if it is a plain image number such as `IM0007.dcm`. The same goes for the name of a folder that holds only such files. Otherwise the message describes the place without the name. This also applies to messages about patient folders that do not fit together.

### Incomplete files

A file is incomplete if it ends in the middle of an element or sequence, or if an uncompressed image holds less data than its rows, columns, samples, frames and bits need. CT and MR images and secondary captures without any image data, other MR or CT objects of a DICOM class that declare rows but hold no image, a dose grid without its values, and images that hold more frames than they declare are reported as well.

An interrupted copy can leave an empty file or a file of nothing but zeros. Such a file counts as incomplete if its name could be that of an image: without a suffix, with a number behind the last dot, or with `.dcm`, `.dicom` or `.ima`. A placeholder that iCloud leaves for a file it has not downloaded (`.name.icloud`) is judged by the same rule. Only the first 132 bytes are looked at for this. Empty files with another suffix, hidden files and the icon files of the Finder are excluded and counted.

An interrupted copy can also leave a file of full size with zeros in place of the missing part. Such a file counts as incomplete if the zeros stand where a sequence item, an element or a number should be. Zeros at the end of a file are accepted as padding only after image data or, in a structure set, after the ROI observations. Nothing marks the end of a plan or of a dose object without a grid, so there they are reported.

Five cases cannot be recognized:

- A structure set, a plan or a dose object without a grid that was cut exactly between two top-level elements reads like a complete, shorter file.
- Zeros in uncompressed image data look like black pixels, and in a dose grid like no dose.
- Zeros that reach only into the last value of a file, or fewer than eight zeros after it, look like padding. That last value may be cut short.
- Compressed images are checked for their end marker and, for JPEG, JPEG 2000 and RLE, [their structure](#comments-in-image-data), but not decoded. A file that lacks only the last bytes of that marker is accepted, because all image data is present. The same holds for the padding byte that can end a deflated file.
- An image without usable dimensions has nothing to compare its data with.

### Leaving files out

**Files without an image are always left out**, also without a request. These are:

- files of the class Raw Data Storage, which some scanners export with the images;
- files labelled MR or CT that hold no image and no spectroscopy data, such as scanner protocols, documents, reports and other data in a maker's own format.

An MR or CT file that is not a secondary capture is treated so if its class is not one of the DICOM MR or CT image or MR spectroscopy classes, it has no pixel or spectroscopy data, and it either has a private class or declares no rows. A secondary capture without its image, and a file of another DICOM class that declares rows but has no image, stop the batch, because the image is missing.

Written out, such files would be almost empty. One may lie in the same series as images that are written, and no image is missing without it. The app and the report state how many there were; the report counts them together as `raw_data`. A patient folder with nothing but such files stops the batch, so that no patient goes missing unnoticed. So does one of them that is damaged or incomplete.

By default, any other file that cannot be accepted stops the whole batch. The engine can leave out, on request:

- files of unsupported types, such as PET, dose reports and segmentations;
- images that declare burned-in annotations or carry an overlay, and screen captures and dose or protocol pages;
- whole patient folders, given by their number.

**Screen captures and dose or protocol pages stop the batch**, because their picture can show the name of the patient. An MR or CT image is treated as one in two cases:

- its ImageType names a screen save, screen shot, screen capture, dose info, dose report or protocol (also `DOSE` or `PROT`);
- it is a secondary capture that does not declare `NO` for BurnedInAnnotation and lacks the image position or orientation.

The picture itself is not looked at. A page with another class and ImageType passes. So does a secondary capture that declares `NO` or has a position and orientation, unless its ImageType says that it is a page.

**Only whole series are left out.** If other files of a series are written, a file of that series still stops the batch, because a series with a missing image looks complete. A file that cannot be read whole, and a file without valid UIDs, is never left out by itself. In these cases the patient folder can be left out. A file of an unsupported type, with an annotation or overlay, or that is a screen capture or page, is left out without a check whether its image data is complete.

**What is left out still takes part in the checks between patient folders.** One study, series, patient ID, image or frame of reference in two patient folders stops the batch. So do two patient IDs in one folder, and a file that [refers to a file in another patient folder](#uids-and-references). It makes no difference whether the files concerned are left out as files without an image, by type or by annotation. Such a conflict can mean that other files are in the wrong folder too.

Patient names that differ only in empty components or component groups at the end, or in repeated or outer blanks, are the same name in these checks. So are names that differ only in capitals, if all files concerned have the same, non-empty patient ID; the output replaces the name anyway. Without such an ID, a difference in capitals stops the batch, and a difference in accents always does. A message about mixed up patient folders does not advise to combine folders or to move files between patients if the recorded IDs or names would stop the next check; they have to be corrected in the source system first. Inside one folder, different patient IDs are taken for one person only if shared studies connect them, while different names under one patient ID are taken for one person recorded in two ways. Files that are linked are not advised to be moved apart.

There are two exceptions inside one patient folder: copies of a file that is left out, and a patient name that such a file spells in another way while all files have the same patient ID. A file that cannot be read cannot be compared. Symbolic links and read errors stop the batch in left-out folders as well.

**A conflict does not stop the batch if all patient folders involved are left out as a whole.** Leaving out one of them is not enough, because the other may hold files of the same patient. The app offers all of them together, with nothing ticked in advance.

Names, numbers and dates in files that are left out as files without an image, by type or by annotation are also [searched for in the labels](#names-numbers-and-dates-in-labels) of the same patient. JSON sidecars of a left-out folder are not read. Sidecars of a modality other than MR, such as CT or PT, are always left out and counted, because the rules for sidecars are made for MRI. What they say about the patient is still searched for in the labels.

The report states how many patient folders and files were left out, by type and with the number of files without an image, without the folder numbers. A structure set that was drawn on images that are left out is still written; the report states [how many of its images are missing](#uids-and-references).

## Folder numbers that the files record

The patient folder number is written to the output as patient name and ID. If the folder is named with a real record number, that number is published. The check therefore compares each folder number with what the files of the folder record, and names the folders found (`record_numbers`):

- the patient ID, the other patient IDs and the trial subject IDs;
- numbers in the name of the patient or of the responsible person;
- the accession number, study ID, admission ID and medical record locator;
- dates, written with the year first or last, with two or four digits.

Only numbers of five or more digits are compared, because shorter numbers can meet by chance. A number that is this long only with zeros in front counts if the files write it that long, too. If JSON sidecars are cleaned, what they record counts too.

A run stops if a folder number is found, until this is confirmed: the app asks, and the engine takes `--accept-record-number` for each folder. It is better to rename such folders with study numbers. The report states how many folders were accepted, as `record_numbers_accepted`. Folders that are left out do not count. Files that were pseudonymized before with the same number also match. An exception is output of this tool: the folder number that it wrote as patient name and ID is not counted. A record number that the files do not record is not recognized.

## JSON sidecars and their patient

The following applies if JSON sidecars are cleaned. What a sidecar says about the patient is used in the search of the [labels](#names-numbers-and-dates-in-labels) and to hide names in messages. A sidecar of an MRI series stops the batch if it belongs to another patient than the images of its folder. The surest sign decides: its series or study UID, then its patient ID. A patient ID that is found in no folder stops the batch too, if the files of its folder record patient IDs and neither one of them nor the ID in the sidecar is the folder number. Then the patient name decides: the batch stops if the name fits another folder better than this one, or if it does not fit the name in this folder's images. Word order, accents, words written together, missing words and initials beside a whole word make no difference. If the images of the folder do not name their patient, the batch stops only if the name is that of another folder or nearly so. A sidecar that is only in iCloud stops the batch. See [MRI JSON sidecars](MRI-JSON-SIDECARS.md).

## What is removed or cleared

- Private tags, retired curve groups, and dates and times are removed or cleared, unless you ask to [keep time intervals](#keeping-time-intervals). The only private values that stay are the [Philips MR scale values](#philips-mr-scale-values), listed [diffusion values](#diffusion-values) and the [slice count of Siemens mosaics](#siemens-mosaic-slice-count).
- Free text (LT, ST, UT), URLs and known identifying attributes are removed or cleared. Other patient-group attributes are cleared, except PatientSex, PatientSize, PatientWeight, PatientAge and AnatomicalOrientationType. The last one says whether positions refer to a two-legged or a four-legged frame; it stays if it is exactly `BIPED` or `QUADRUPED` and is emptied otherwise.
- Public attributes that the DICOM dictionary does not know, and directory, command or file-meta elements inside a dataset (groups 0000, 0002, 0004 and 0006) are removed. A few unknown attributes that are on the clearing list are emptied instead. Seventeen recent standard attributes that pydicom 3.0.2 lacks, twelve of them for RT Dose, are registered so that they are judged like other attributes.
- Binary values are removed unless they are image, lookup-table, spectroscopy or field-outline data, or the vectors in a deformation grid of a deformable registration. This removes color profiles, embedded documents, digital signatures and certificates, and encrypted attributes.
- Required type-2 attributes may remain present with empty values.
- In the enhanced and legacy converted enhanced MR and CT classes, in MR spectroscopy and in deformable registrations the standard requires DeviceSerialNumber with a value. If a file of these classes has one, it becomes `REMOVED`; in other classes and inside items it is emptied. Dates and times that the standard requires with a value in these classes stay empty, unless you [keep time intervals](#keeping-time-intervals) and they are among the attributes it moves. In registrations it moves only the study date and time.

- AcquisitionContextSequence, which multi-frame images must have, stays without its items.
- ContentLabel, which people type, becomes `REMOVED` in every file that has it.

Removing private tags may remove vendor-specific quantitative information. Clearing dates also removes temporal information.

## Keeping time intervals

This is off unless you ask for it (`--keep-intervals`). It keeps the number of days between the examinations of a patient, and the times within a day, so it publishes more than the default.

For each patient folder and run, a secret number of days from 365 to 3650 is chosen at random, or given by a [project key](#adding-patients-and-later-scans), and every kept date of that folder is moved back by it. The number is not stored, printed or reported. There is no rollover: dates, date-time pairs and date-times agree, and differences in whole days are exact. For each folder and day, times count from the first listed time of that day, cut to whole seconds, which is written as `000000`. Fractions of a second stay as written. Between different days the hours are lost.

Only these attributes are kept, wherever a date and its time stand at the same level:

| Kept | Attributes |
| --- | --- |
| Date and time pairs | StudyDate and StudyTime, SeriesDate and SeriesTime, AcquisitionDate and AcquisitionTime, ContentDate and ContentTime |
| Date-times | AcquisitionDateTime, FrameAcquisitionDateTime, FrameReferenceDateTime |
| Times | ContrastBolusStartTime and ContrastBolusStopTime, dated by the AcquisitionDate of their level, else that of the file, else the date of its AcquisitionDateTime |

In RTSTRUCT, RT Dose, RT Plan and registration (REG) files only StudyDate and StudyTime are moved. StructureSetDate, RTPlanDate, the content date of a registration and their other dates and times stay emptied, because one contouring, planning or export day is often shared by many patients. All other dates and times are removed or cleared as without the option, among them InstanceCreationDate, the source strength reference date and time, calibration and device dates, the birth date, and scheduled, performed, approval and review dates.

A value is emptied and counted if it is not valid:

- A date must be one real date of 8 digits from 1985-01-01 to today, and not a birth date that the folder records.
- A time must be `HHMMSS`, with 1 to 6 digits of a fraction or without. `000000`, with any fraction, stands for "unknown" in many files: it is emptied and never counts as the first time of a day.
- A date-time needs a date and a time as above, without a UTC offset. Otherwise all of it is emptied.
- A time without a valid date is emptied, and so is a value whose declared representation is not that of the dictionary.

**Around midnight** dates stay and times are emptied. This happens on two days in a row if the first time of the second day is within 6 hours of the last time of the first, and on the day of a contrast time and the day before if that time is more than 12 hours from the acquisition time; a contrast time in a file without an acquisition time is not compared. A date-time of such a day is emptied as a whole, its date included.

**Ages.** A folder is not moved, and all its dates are emptied, if a file records an age of 90 years or more, if a recorded age at the date of its file plus the time to the latest date could reach 90, if the latest date is 90 years or more after a recorded birth date, or if a recorded birth date is not one real date of 8 digits. Files that are left out count here too. A folder without a valid date is not moved either. Both kinds are reported as one number.

The check, the end of the run and the report give `time_intervals`: the number of folders moved and not moved, and of values not kept.

**Limits.**

- One real date that somebody knows reveals all dates of that patient. A date left in the pixels or in a label does the same.
- The pattern of intervals can identify a patient.
- A date that several patients share, such as a placeholder or the day on which a batch was processed, links their numbers of days.
- A placeholder time other than midnight that is the first time of a day shifts the other times of that day by an amount that can be guessed.
- Runs cannot be combined: each run chooses new numbers, unless both use the same [project key](#adding-patients-and-later-scans). Process later scans together with the earlier ones.
- Weekday, season and the hours between days are lost.
- In a batch with dates, a folder without them can itself suggest an age near 90.

The output is pseudonymized and does not meet Safe Harbor. No conformance with an option of DICOM PS3.15 is claimed.

## Adding patients and later scans

A structure set, dose, plan or follow-up scan can arrive after a batch was delivered.

- Give the same patient the same folder number, spelled the same way (`7` and `007` are two patients), and a new patient a new number.
- Process later files into a new output folder. Keep every output folder as it is, and never copy folders of one output into another, because each run numbers its files from `Series_0001` and `Image_000001`.
- Without a project key, files of different runs have unrelated UIDs. If old and new files of a patient belong to each other, process the original files of both together.
- With the same project key, they fit: a run gives a source UID of a patient folder the same new UID as every other run with that key.

**The project key** is off unless you use it. `--create-project-key FILE` writes a new one, and `--project-key FILE` uses it. Each new UID is derived from the key, the patient folder number and the source UID, so two patient folders still never share a new UID. With [kept intervals](#keeping-time-intervals), the number of days of a folder comes from the key and the folder number, so later runs move it by the same number. The times of a day still count from the first time among the files of that run, so times of different runs cannot be compared.

- The key does not help for output that was made without it.
- Keep the key file private and backed up, and never with the output. Whoever has it and the original UIDs, for example from an image archive, can find out which output file comes from which original.
- Outputs made with one key can be linked with each other.
- If the key is lost, later batches cannot be linked.

The key file must lie outside the input and output folders. The report says that a key was used (`project_key`). The key, its path and any value that identifies it are not written to the report, the events, the recovery record or a message.

## Diffusion values

Some scanners store the b-value or the diffusion direction of an MR image only in private attributes. DICOM PS3.15 2026e lists some of these in Table E.3.10-1, Safe Private Attributes, and these are kept:

| Attribute | Private creator | Kept if it is |
| --- | --- | --- |
| (0019,xx0C) b-value | `SIEMENS MR HEADER` | one whole number from 0 to 99999, stored as IS |
| (0019,xx0D) directionality | `SIEMENS MR HEADER` | DIRECTIONAL, BMATRIX, ISOTROPIC or NONE, stored as CS |
| (0019,xx0E) gradient direction | `SIEMENS MR HEADER` | three numbers from -1.01 to 1.01, stored as FD |
| (0019,xx27) b-matrix | `SIEMENS MR HEADER` | six numbers from -100000 to 100000, stored as FD |
| (0043,xx39) b-value | `GEMS_PARM_01` | one to four whole numbers, stored as IS: the b-value from 0 to 99999, to which GE can add 1000000000, then numbers between -10000 and 10000 |
| (2001,xx03) b-factor | `Philips Imaging DD 001` | one number from 0 to less than 100000, stored as FL |
| (2001,xx04) code of the diffusion direction | `Philips Imaging DD 001` | one capital letter, stored as CS |

- They are recognized by the private creator and stay at the same tag, together with the creator text. Values stored as UN are kept if their bytes are such values.
- A value that is not as described is removed.
- In directions and b-matrices, numbers closer to zero than 0.0000000001 are rounding noise and are written as 0. The same is done for a Philips b-factor below 0.001.
- They stay at every nesting level of the public attributes. In the private frame sequence of Philips that is described [below](#philips-mr-scale-values), only the Philips values stay.
- The public attributes DiffusionBValue and DiffusionGradientOrientation stay as well. The engine does not fill them from private values.

**The directions that GE and Philips store in private attributes are not in that table and are removed**: (0019,xxBB) to (0019,xxBD) of `GEMS_ACQU_01` and (2005,xxB0) to (2005,xxB2) of `Philips MR Imaging DD 001`. If an image has a b-value and the output lacks the b-value or the direction because it is only in private attributes, the check, the end of the run and the report state for how many images this is so. United Imaging stores a b-value in (0065,xx09) and a direction in (0065,xx37) of `Image Private Header`, and older Siemens software keeps both only in its CSA header, (0029,xx10) of `SIEMENS CSA HEADER`. These are removed and counted in the same way. Only the places named here are recognized. A b-value of zero does not count, and a direction counts only beside a b-value. If you need the values, convert the original files, or note them before you go on.

## Siemens mosaic slice count

A Siemens mosaic image holds several slices in one picture. Converters need the number of slices to divide it. This number is kept:

| Attribute | Private creator | Kept if it is |
| --- | --- | --- |
| (0019,xx0A) number of images in the mosaic | `SIEMENS MR HEADER` | one whole number from 1 to 1024, stored as US |

**This attribute is not in DICOM PS3.15 Table E.3.10-1.** It is kept although the table does not list it. If the output of a mosaic image lacks the number, the check, the end of the run and the report state for how many images this is so (`mosaics_without_count`).

## Time steps of dynamic series

Dates and times are removed, unless they are [moved](#keeping-time-intervals). A dynamic MR or CT series, such as a perfusion series, that states its time points only in AcquisitionDateTime, AcquisitionTime or ContentTime therefore has no usable time step in the output, and a converter can write another value, such as the repetition time, as the step between volumes. The order of the images stays. The check, the end of the run and the report state for how many images this is so (`time_steps_removed`). Note the time step from the source before you go on.

With [dates moved](#keeping-time-intervals), the clock values that are written keep the step, and such a series does not count. It still counts if a value that carries the step is not written: its folder is not moved, the value is emptied around midnight, is `000000` or not valid, or has no date beside it, or the time points lie on different days, between which the hours are lost.

A series counts, with all its images, if images at the same place (position and orientation) with the same echo time, inversion time and image type were acquired at different times, and nothing that stays gives the step. A multi-frame file counts as one image. The time is AcquisitionDateTime, else AcquisitionTime, else ContentTime, whichever first differs at a place; so images made twice from one acquisition can count if only their ContentTime differs. The step is known if TriggerTime, FrameReferenceTime, TemporalPositionTimeOffset or NominalCardiacTriggerDelayTime differs between them, if TemporalResolution is given, or if the median step agrees with RepetitionTime within 10 percent, as in functional MRI. TemporalPositionIdentifier gives only the order. In multi-frame files the times are FrameAcquisitionDateTime or FrameReferenceDateTime. Series with a diffusion b-value above zero in a [recognized place](#diffusion-values) are not counted. Images without position, orientation or a valid time are not used to judge a series, but are counted with it when it counts.

## Comments in image data

Compressed images can carry text beside the picture. In JPEG, JPEG-LS and JPEG 2000 images, high-throughput JPEG 2000 included, these parts are overwritten with zeros of the same length, so the picture and the division into frames stay as they are:

- comments and application data such as Exif, with the preview image in them. The few bytes that decoders need stay: the resolution, and the color transform of Adobe and JPEG-LS files;
- in JPEG 2000 files with boxes, all boxes but those that describe the image;
- everything behind the end of an image.

An image whose structure cannot be followed is reported as unreadable image data. In RLE images, unused parts of the header of each frame and bytes behind the data of each segment are overwritten with zeros. **A compressed format that cannot be searched stops the batch**, such as JPEG XL and video formats. Export such images again uncompressed or as JPEG, JPEG-LS, JPEG 2000 or RLE, or leave out the patient folder. In uncompressed images, bytes beyond the size that the dimensions need are cut off, and offset tables, which only compressed images have, are removed. So that the image data is never cut to fit an emptied value, rows, columns, frames, samples, bits allocated and planar configuration are treated strictly. One whole number in a value representation that the DICOM dictionary does not give the attribute is read and written in that of the dictionary. Anything else there, and a value that is no number, makes the file unreadable. If the extra bytes are not zeros and are as many as another frame has, the file stops the batch, because its image data and its dimensions do not match. A YBR_FULL_422 image takes two thirds of rows × columns × 3 and is cut to that. A file of one frame that is labelled so and holds exactly the full size of three samples is mislabelled and is not cut.

## Unused bits in uncompressed images

If BitsStored is smaller than BitsAllocated, the bits above the stored ones are no part of the pixel values, but can hold other data, such as an old overlay whose attributes another program has removed. In the top-level uncompressed pixel data of 8 or 16 bits they are set to zero, or to the sign for signed values. Pixel values within the stored bits do not change, and a file that is zero-filled or sign-extended throughout is written as it is.

**The data stays as it is if the header cannot be relied on:** HighBit is not BitsStored − 1, HighBit or PixelRepresentation is missing or unusable, BitsAllocated is above 16, or PixelPaddingValue, PixelPaddingRangeLimit, SmallestImagePixelValue or LargestImagePixelValue is empty, declared as binary data or outside the range that BitsStored allows. In the last case the header states too few stored bits, as in some CT files that are padded with values outside the 12-bit range. Such files do not stop the batch. If BitsAllocated or BitsStored is missing or contradicts the other, the unused bits cannot be told apart at all, and nothing is counted.

The `scan` and `complete` events and the report state how many images had data above their stored bits removed (`unused_bits_cleared`) and how many keep such data (`unused_bits_unclear`). A header that states too few stored bits and names no such value cannot be recognized: the upper bits of its pixel values are then lost.

**Data inside compressed images is not examined** for unused bits, and neither is pixel data nested in a sequence.

## Philips MR scale values

Philips MR scanners store a scale intercept and a scale slope in private attributes, apart from the public rescale values. The scale slope can differ from scan to scan, so signal intensities of two scans cannot be compared without it. Ratios within one series with one scale slope, such as ADC, do not need it. Both values are kept:

| Attribute | Private creator | Value |
| --- | --- | --- |
| (2005,xx0D) scale intercept | `Philips MR Imaging DD 001` | one number |
| (2005,xx0E) scale slope | `Philips MR Imaging DD 001` | one number |

- DICOM PS3.15 2026e lists both in Table E.3.10-1, Safe Private Attributes.
- They are recognized by the private creator, not by their position, and stay at the same tag. The creator text is kept with them, because without it they have no meaning.
- Each must be one finite number stored as FL (or as UN, if its bytes are such a number). Anything else is removed.
- Multi-frame files hold them for each frame in the private sequence (2005,xx0F) of `Philips MR Imaging DD 005`. That sequence stays with these two values, the Philips [diffusion values](#diffusion-values) and nothing else in it.
- All other private attributes are removed, also those in the same blocks.

## Short text

Short text (LO, SH, UC) keeps its value only for the 55 attributes below, at every nesting level. All other short text is emptied.

- Series and structure labels: SeriesDescription, ContrastBolusAgent, SequenceName, ProtocolName, ROIName, ROIObservationLabel.
- Equipment make, model and software: Manufacturer, ManufacturerModelName, SecondaryCaptureDeviceManufacturer, SecondaryCaptureDeviceManufacturerModelName, SecondaryCaptureDeviceSoftwareVersions, SoftwareVersions, ReceiveCoilManufacturerName, TransmitCoilManufacturerName, AlgorithmVersion, AlgorithmName, ManufacturerModelVersion.
- Acquisition and display: ImagedNucleus, VideoImageFormatAcquired, DigitalImageFormatAcquired, ContrastBolusRoute, TriggerSourceOrType, CardiacFramingType, PVCRejection, FilterType, ConvolutionKernel, ReceiveCoilName, TransmitCoilName, PulseSequenceName, MultiCoilConfiguration, MultiCoilElementName, ApplicableSafetyStandardDescription, ASLTechniqueDescription, ASLCrusherDescription, ASLBolusCutoffTechnique, ImageFilter, StackID, DimensionIndexPrivateCreator, FunctionalGroupPrivateCreator, DimensionDescriptionLabel, FrameLabel, RescaleType, WindowCenterWidthExplanation, LUTExplanation, ModalityLUTType, LUTLabel.
- Radiotherapy: FluenceModeID, SourceIsotopeName.
- Coded entries: CodeValue, CodingSchemeDesignator, CodingSchemeVersion, CodeMeaning, CodingSchemeRegistry, LongCodeValue, MappingResourceName.

PatientSex, PatientSize, PatientWeight and the capped PatientAge also stay, and AnatomicalOrientationType if it is exactly `BIPED` or `QUADRUPED`.

Local names for protocols, series, ROIs and procedure codes stay and can name a person or a site, apart from [what is replaced in labels](#names-numbers-and-dates-in-labels). Review them before sharing. Coded strings (CS) are kept without checking them against the standard's terms.

## Names, numbers and dates in labels

People can type 29 of these texts, so a label can repeat the patient's name, a record number or a date. The engine replaces such parts with `X`: for a patient Smith, `Smith T2 14.9.25` becomes `X T2 X`. It looks for what the files of the same patient folder record:

- **Names of the patient** and of the responsible person, in any case, with or without accents, with `ue` for `ü`, joined (`JSmith`, `SMITHJOHN`), or written together with label words and settings (`SmithT2`, `GTVSmith`). A given or middle name of three or more letters is also found with the initial of a family name joined behind it, such as `JohnS`, unless the given or middle name is itself a label word, or the two spell one that the engine knows. An initial such as `Þ`, `Æ` or `Ø` is also found as `TH`, `AE` or `OE`. A complete name of two or three words with four or more letters is found in every order, also if it is made of usual words or two-letter words, such as `Le Van An`; a name recorded without `^` that consists of imaging words alone, such as `HEAD NECK` for a phantom, stays. A name with `QA` or `QC` in it, such as `MRL QA Phantom`, is not looked for in every order.
- **Names of staff**, such as physicians and operators, if they have five or more letters. A family name in two words, such as De Luca or O'Neil, counts as one.
- **Patient IDs and trial subject IDs** with four or more digits, or four or more characters if they mix letters and digits. Separators make no difference, unless the ID has only four digits, nor do zeros before two or more digits: `HN012` and `HN 12` match `HN-012`.
- **Numbers of five or more digits** from the accession number, study ID, admission ID and medical record locator.
- **Dates** in the usual spellings, such as `14.9.25`, `250914`, `Sep 14`, `9/14`, `0914` and `09/2025`.

Any complete date with a four-digit year, a month name with such a year, and any number of seven or more digits is replaced as well, whether the files record it or not. So are [ages above 89 years](#patient-age) written with a unit or after `age`. A month name may be joined to the word before it if a capital letter or an ordinal marks where it starts, such as `SimMarch2025`, `CTMar2025` or `14thMarch2025`. Names of metal artifact reduction stay, unless a day and a year follow: `iMAR`, `O-MAR`, `Smart MAR` and `MAR` in capitals directly after small letters. The patient folder number stays, because it is published anyway. If [JSON sidecars](#json-sidecars-and-their-patient) are cleaned, what they say about the patient is looked for as well.

Different structure names (ROIName) of one patient stay different: if two names would both become `GTV X`, the second becomes `GTV X_2`. The same name gets the same result in every structure set of that patient. The short ROIObservationLabel gets no such number.

The report counts the different labels that were changed, by attribute, and does not show them.

The search has limits. These stay in a label:

- Nicknames, misspellings, shortened names, single initials, and names that the files do not record, such as those of relatives or of a patient in another folder.
- Names of institutions and places, and staff names that are also a job title, a department or the name of a scanner.
- Parts of a name that are usual words in labels, such as Long or White, or usual two-letter abbreviations, unless another hidden part stands beside them.
- Short or usual IDs, unless a hidden part stands beside them: up to three digits, up to three characters if they mix letters and digits, up to two letters, four digits that end in 00 or 50, and what reads like a setting, such as `B1000` or `T2W`. The same holds for what is left of an ID without its zeros: `123` for `00123`, or `A 1` for `A-001`.
- A name inside a longer unknown word, such as `Smithson`; a two-letter name written together with other letters or digits; a single Chinese character.
- A given or middle name with the initial of the family name joined before it in capitals only or small letters only, such as `GSOFIA` for a patient Garcia, Sofia.
- A month joined to a word without such a mark, such as `CTMAR2025` or `simmarch2025`, unless the files record its month and year or the complete date.
- Day and month without a year if the numbers could be something else, such as `3-5`, `9 14`, `3.5` or `fx 3/5`.
- Dates that the files do not record if the year has two digits or is missing, or if only spaces separate the numbers and one has a single digit (`14 9 2026`). Dates with a month named in a language other than English. Times, ages up to 89 years, and higher ages [written in another way](#patient-age).

The other 26 texts are not searched, because programs write them or they come from published lists: equipment, radiotherapy and coded entries, ImagedNucleus, StackID, DimensionIndexPrivateCreator, FunctionalGroupPrivateCreator, RescaleType and ModalityLUTType.

## RT Dose and RT Plan

Kept: geometry, monitor units, dose values and their scaling, control points, fractionation, prescriptions given as numbers, dose-volume histograms and coded entries. References between images, structure set, plan and dose are remapped together and still match. A reference to an object outside the batch gets a new UID too.

Changed or lost:

- Text that the standard requires but that people type gets a fixed value: RTPlanLabel becomes `Plan`; ApplicatorID, GeneralAccessoryID, DeviceLabel, EntityLongLabel and PatientAdditionalPosition become `REMOVED`.
- Other typed text is emptied. This includes RTPlanName, BeamName, DoseReferenceDescription, DoseComment, TreatmentMachineName, MaterialID and the identifiers of wedges, blocks, boluses, compensators and sources. Beams can still be told apart by BeamNumber, and prescriptions by DoseReferenceNumber, structure type and ROI number.
- Dates are emptied; [keeping time intervals](#keeping-time-intervals) moves StudyDate and StudyTime only. In a brachytherapy plan this includes SourceStrengthReferenceDate and SourceStrengthReferenceTime, which the standard requires. The source strength on the day of treatment can then no longer be calculated.
- RTAssertionsSequence, which records who approved a plan and when, and UDISequence, which holds device identifiers, are removed.
- Private attributes are removed. Planning systems can store machine or optimization data in them.

SeriesDescription is kept, as for images. Check whether the planning system writes the plan name or other local text into it.

## Registrations

Spatial Registration and Deformable Spatial Registration objects (modality REG) are accepted without a request.

A registration that cannot be used or judged stops the batch:

- A rigid registration needs at least one item in RegistrationSequence, and every item a matrix registration with at least one matrix.
- A deformable registration needs at least one item in DeformableRegistrationSequence, and every item a SourceFrameOfReferenceUID. An item without a deformation grid is accepted.
- Every matrix, before and after a deformation too, has 16 finite numbers and the type RIGID, RIGID_SCALE or AFFINE.
- A deformation grid has three positive whole dimensions, three positive resolutions, a position, an orientation and exactly 12 bytes of vectors for each point. With fewer or none the file is incomplete, with more it is unreadable. The vectors themselves are not looked at, because NaN means an undefined deformation.

Kept: the matrices, the grid and its vectors, unchanged, and coded entries. Frames of reference, instances, series and studies get the same new UIDs as in the images of the patient.

Changed or lost:

- ContentLabel, which the standard requires but people type, becomes `REMOVED`.
- ContentDescription and the comment on a transformation are emptied, ContentCreatorName and all dates and times too, except that [keeping time intervals](#keeping-time-intervals) moves StudyDate and StudyTime. ContentCreatorIdentificationCodeSequence is removed.
- Some of these the standard requires with a value, such as the content date and time. They are written empty. DeviceSerialNumber, which a deformable registration also requires, becomes `REMOVED`. Whether planning systems import such a file has not been tested.

Deformation vectors are kept only in the grids of deformable registrations; anywhere else they are removed.

A registration can refer to objects that are not in the output. It is written, and the report states how many of the instances it refers to are in the output and how many are not (`registration_references`): images, the instances of its reference lists, and the fiducials, segmentations and structure sets that a matrix was made from. Studies and procedure steps are not counted. A registration that has a frame of reference which no written MR, CT or RT Dose file of the patient has is counted in `registrations_without_frame`; frames that DICOM defines, such as a brain atlas, do not count. A reference to another patient folder stops the batch, as for [all files](#uids-and-references).

## Character sets

Files often hold text in another character set than they declare. Text that is not plain ASCII is judged by its bytes:

- What is valid UTF-8 is read as UTF-8 if the file declares no character set or Latin-1, or if the text could not be a text of the declared single-byte set.
- Chinese, Japanese and Korean text that is valid UTF-8 is read as UTF-8, whatever the file declares.
- What does not fit the declared character set is read as UTF-8 if it is valid UTF-8.
- A text of which only a few characters do not fit, for example because a program cut it after a number of bytes, is read in the character set that fits most of it. The rest shows as `�` or `?`.
- Everything else is read as Latin-1. That can show wrong letters, but loses nothing.
- Text with escape sequences, which switch between character sets, is read as declared.

A file with such a text is written in UTF-8 and declares it (`ISO_IR 192`). Names in a character set that no file declares, such as Cyrillic, Chinese or Japanese, are still found in labels that hold them in the same form: the same bytes, with letters of the same case. The label shows wrong letters, so look at such labels before you share them.

## Declared value representation

The DICOM dictionary decides what an attribute means. The value representation (VR) declared in the file can only make the treatment stricter.

- A known attribute stored as UN (unknown) is read with its dictionary VR and treated like any other. Number lists over 64 KB, such as very detailed contours, are always stored this way in explicit VR files.
- An identity-bearing attribute (name, date, date-time, time or application entity) is cleared whatever VR the file declares. The only exceptions are the dates and times that are [moved](#keeping-time-intervals), and only if they are declared with their dictionary VR.
- A UID stored as text or bytes under another VR is remapped and written back as UI. If the declared VR is free text the value is emptied, and if it is UN the attribute is removed. Numbers or items under a UID attribute are removed.
- A sequence attribute that is not a sequence, or the reverse, is removed.
- Any other value in a VR that its attribute does not allow is emptied or removed. One numeric VR in place of another is accepted.
- A number written as text (IS or DS) stays only if each value is one number. Text, a UID, or a date or telephone number with separators is emptied: in a damaged file these attributes can hold anything. A decimal comma such as `1,5` stays. Numbers stored in binary form are kept as they are.
- Image position, orientation and pixel spacing, contour coordinates, dose grid offsets and scaling, and leaf and jaw positions are not emptied. If one of these holds something other than finite numbers, the scan reports the file as unreadable.

## Patient age

An age above 89 years is written as `090Y`, following the age category in the US Safe Harbor list, 45 CFR 164.514(b)(2)(i)(C). A value that is not an age (1 to 3 digits followed by D, W, M or Y) is emptied, and `45Y` is written as `045Y`. This is one rule; it does not mean that output meets Safe Harbor.

In the [searched labels](#names-numbers-and-dates-in-labels), an age from 90 to 129 is replaced with `X` if it stands with a unit of years, such as `94Y`, `94 yo` or `94 years`, or after `age`. `90Y` alone stays, because it also means the isotope yttrium-90; `90 yo` and `age 90` are replaced. If a file records an age above 89 years, that number is also replaced beside `M` or `F`, as in `94F`. Ages written in other ways stay.

## UIDs and references

Patient-specific UIDs and nested references are remapped consistently within each patient folder. New UIDs are random in each run, or derived from a [project key](#adding-patients-and-later-scans). **Each patient folder has its own new UIDs**, also for equipment, for clocks that several devices share, and for objects that are not in the batch. If files in two patient folders name the same scanner or the same missing object, the output does not show it. The equipment itself can still be recognized from kept labels such as manufacturer, model and software version. SOP-class, transfer-syntax, and listed structural and coding-scheme UIDs are kept if they are valid UIDs. So are UIDs that DICOM itself defines, such as the frames of reference of brain atlases, except as the instance, series or study UID of a file; they do not link patients. The list is that of pydicom 3.0.2. File meta is rebuilt and synchronized; preambles are zeroed. The instance, series and study UID of a file must consist of digits with single dots between them, up to 64 characters; zeros may lead a component, because these UIDs are replaced, and two UIDs that differ only in such zeros are different UIDs. SOP class and transfer syntax UIDs, which reach the output, must be valid without them. A study or series belonging to more than one patient folder stops the batch. Shared FrameOfReferenceUID, ReferencedFrameOfReferenceUID, RelatedFrameOfReferenceUID or SourceFrameOfReferenceUID values across patient folders also stop it; repeated values within one patient remain allowed. Synchronization and equipment identifiers are outside this patient-relative spatial check. Atlas spaces with a UID of another origin are not an approved exception.

Structure sets can refer to images that are not in the output, because they were left out or were never in the batch. Such a structure set is written, and the report states how many of the images it refers to are in the output and how many are not, added up over all structure sets. An image in another patient folder is different: it stops the batch.

**No file may refer to a file in another patient folder.** This covers every type of file, so also an image that names a localizer, a plan that names a structure set and a dose that names a plan. Any UID counts, in any attribute and at any nesting level, if it is the instance, series or study UID of a file in another patient folder. Such a link usually means that a file is in the wrong folder. In the output, the reference would lead nowhere. Output verification rejects any output in which two patient folders have a UID in common, except UIDs of file classes, coding schemes and other definitions.

A UID that belongs to no file of the batch cannot be assigned to a patient, so it does not stop the batch.

## Markers written to output

Every output file carries these top-level attributes:

| Attribute | Value |
| --- | --- |
| PatientIdentityRemoved | `YES` |
| DeidentificationMethod | `DICOM Anonymizer policy 2.0-build15; review retained content` |
| LongitudinalTemporalInformationModified | `REMOVED`; `MODIFIED` in the files of a folder whose [dates are moved](#keeping-time-intervals) |

Method text inherited from the source is emptied or overwritten, and DeidentificationMethodCodeSequence is removed. The markers state what was done to the metadata. They do not say that image content was assessed.

## What remains

Image pixels, contour geometry, dose and plan values, registration matrices and deformation grids, public quantitative measurements, coded strings, the short text listed above with the replacements described there, and patient sex, age, size and weight are retained. This is not a complete IOD validator, certified confidentiality profile, visual de-identification tool or guarantee of irreversible anonymity.

Compared with the Basic Application Level Confidentiality Profile in DICOM PS3.15 2026e, the deliberate differences are:

- Nine attributes are kept: SeriesDescription, ProtocolName, ContrastBolusAgent, ROIName and ROIObservationLabel (each with [replacements](#names-numbers-and-dates-in-labels)), PatientSex, PatientAge (capped), PatientSize and PatientWeight.
- Listed private values are kept, the [Philips MR scale values](#philips-mr-scale-values) and [diffusion values](#diffusion-values) of Siemens, GE and Philips, as the Retain Safe Private Option allows.
- The [slice count of Siemens mosaics](#siemens-mosaic-slice-count) is kept, although Table E.3.10-1 does not list it.
- With [kept time intervals](#keeping-time-intervals), the listed dates and times are moved instead of removed.
- Five reference sequences are kept with cleaned items: ReferencedStudySequence, ReferencedPerformedProcedureStepSequence, ReferencedPatientSequence, ReferencedImageSequence and SourceImageSequence.

## Checks and publication

A disk-space preflight estimates required capacity. The check gives a value for the DICOM files of each patient folder that are to be written, made from their paths, sizes and modification times (`state`). The app passes the values of the ticked folders to the run (`--expect-folder`), which stops if the files are no longer those that were checked or if another folder was added (`batch_changed`). Staged files are fully read and decoded before atomic publication, including metadata after Pixel Data. The self-audit checks each output element against the lists of what may stay, separately from the cleaning steps, and requires the three markers. Short text and binary values are judged against the retained lists alone. Labels are searched again for the patient's names, numbers and dates; the search is the same as in cleaning, so this finds a label that was skipped, not a name that the search cannot recognize. The images that structure sets refer to, and what [registrations](#registrations) refer to, are counted after cleaning and again in the staged files, and a difference stops publication. References that cleaning takes out, in removed sequences or in UIDs [declared as free text](#declared-value-representation), are not counted. For sequences and coded or numeric attributes it still relies on the same removal tables as the cleaner. A test (`tests/test_ps315_profile.py`) compares the cleaner with Table E.1-1 using `tests/ps315_basic_profile_2026e.tsv`: the tag and action of each single-tag row of the 2026e table, with VRs from PS3.6. The audit is not a conformance check. If [time intervals are kept](#keeping-time-intervals), the audit also compares each written date and time of a moved folder with its source value: one number of days for the folder, and one number of seconds for each folder and day. Output verification has no source. It accepts listed attributes in moved folders only, with dates from 1975-01-01 to a year before today, requires that all files of a folder agree and that the report states as many moved folders, and reports `date_shift_check` as `not_performed`.

The finished folder gets its name in one step that never replaces another folder. Drives formatted as exFAT or FAT32 and some network drives do not offer this; there a plain rename is used, which fails if a folder with anything in it, or a file, has that name. On such drives macOS writes `._` companions beside files; those of the output files are removed before the end.

Failures and handled cancellation remove staging; abrupt process death or power loss can leave hidden staging. So can an output drive that is detached, or an output parent folder that is renamed, during a run: the run then says that the staging folder could not be found, the recovery record stays unmarked, and only you can remove the folder. Sources are not modified. The completed report contains pseudonyms, aggregate counts, versions and audit status, without an original identity mapping. On request the engine also gives a readable summary made from that report: versions, counts, the rules applied and their limits, without paths, folder numbers or label text. It is not stored.

An output can be checked again later with `--verify-output`, including cleaned JSON sidecars. The check only reads. It does not notice a change that leaves a file as this engine could have written it, such as another accepted value in a sidecar, unless `tree_sha256` is compared with the value of an earlier check.

Review retained labels, ROI names, codes, image text and facial anatomy before sharing. On request the engine lists every text kept in the [short-text attributes](#short-text) of the output, with the number of files and patient folders it occurs in and up to 20 of those folder numbers. The list is not stored. It does not cover coded strings, numbers or image text. Absence of a burned-in annotation flag does not establish absence of identifying pixels. Do not upload sensitive data to the project's issue tracker.

Output permissions: the staging folder is created owner-only (0700) and keeps that mode when it is renamed to the published root, so the published root is 0700 and access to the batch depends on that folder. Patient and series folders, DICOM files and the report inside it are not individually restricted: they follow the process umask, which is 0755 for folders and 0644 for files under the common umask 022. The optional recovery record is created 0600 (its parent folder 0700 if newly created) and is never copied into the output. Moving or copying files out of the root can expose them. A test pins these modes; this documents current behavior and does not change it. An exception to the umask is the `Sidecars` folder of a patient: it is created with mode 0700, and the JSON files in it with 0600.

## What differs in Preview 45

Preview 45 (app build 49, engine policy 2.0-build14) differs from the description above:

- Spatial and deformable registrations are unsupported: they stop the batch or are left out.
- Time intervals cannot be kept, and there is no project key. New UIDs differ in every run.
- Images that lose their time step with the dates and times are not counted.
- If a size attribute such as NumberOfFrames is declared with another VR than the dictionary's, it is emptied and the image data is cut to fit, for example a dose grid to its first frame. The run does not say so. Compare the image size of such output with the source.
- Data above the stored bits of uncompressed images is kept, and so are surplus bytes behind a YBR_FULL_422 image. A padding, smallest or largest pixel value that is declared as binary data is removed.
- ContentLabel, which people type, stays as it is.
- Some names and dates stay in labels that are replaced now, such as `sofiag` for a patient Garcia, Sofia, `SimMarch2025`, or a complete name of usual words in another order. `O-MAR 2019` and `Smart MAR 2019` are partly replaced as dates.
- A location in a message can show a number from the study ID, admission ID, medical record locator or trial subject ID.
- Finder aliases are not recognized. They are counted among the excluded files.
- Names under one patient ID that differ only in capitals, or names that differ only in empty components or blanks, can stop the batch.
- A JSON sidecar of a modality other than MR or CT stops the batch, unless unsupported types are left out. The sidecar policy is 1.2.0, which keeps 30 fields fewer, SeriesNumber among them.
- `--verify-output` refuses output with cleaned JSON sidecars.
- The list of kept labels has no folder numbers and stops at 5,000 entries. There is no `--summary`.
- If the output drive is detached or the output parent folder is renamed during a run, hidden staging can remain although the run does not say so. After a rename the run can make the old folder again.
- Sequences nested deeper than 64 levels are not refused as unreadable, and unreadable files are not always named with their place.
- A Study, Series or SOP Instance UID with a leading zero in a component stops the batch, AnatomicalOrientationType is emptied also if it is BIPED or QUADRUPED, and DeviceSerialNumber is written empty in enhanced MR and CT files and MR spectroscopy.
- `--verify-output` of this version does not accept its output, because the policy versions differ.

## What differs in Preview 44

Preview 44 (app build 48, engine policy 2.0-build13) also differs in these points:

- A JSON sidecar whose UIDs and patient ID are unknown stops the batch by its patient name only if exactly the words of that name are recorded in another folder. Any other spelling, and a name that is in no folder, is accepted.
- A JSON sidecar whose patient ID is the number of its folder stops the batch if the images have another patient ID.

## What differs in Preview 43

Preview 43 (app build 47, engine policy 2.0-build12) also differs in these points:

- Screen captures and dose or protocol pages are written without notice if they do not declare a burned-in annotation or an overlay.
- MR and CT files without an image, other than Raw Data Storage, are not left out. They can be written almost empty and counted as processed.
- A folder number that the files record needs no confirmation.
- The slice count of Siemens mosaics is removed, without notice.
- RLE images are not searched. Other compressed formats that cannot be searched do not stop the check; JPEG XL stops the run later with a general message.
- A secondary capture without image data is accepted.
- A cancel during the check can report a sound batch as damaged.
- A JSON sidecar with a negative SliceTiming value or an orientation value just above 1 stops the batch.
- Diffusion values of United Imaging, and values that are only in the Siemens CSA header, are removed without being counted.
- Ages above 89 years stay in labels.
- Images are numbered in the plain order of the source file names, so `10` comes before `2`.
- What JSON sidecars say about the patient is not used for labels, and a sidecar of another patient is accepted. An iCloud placeholder of a sidecar is only counted as excluded.
- A run does not compare the files with those of an earlier check.
- Of what macOS and Windows store beside the patient folders, only `.DS_Store` and AppleDouble companions are passed over.
- `--verify-output` of later versions does not accept its output, because the policy versions differ.

## What differs in Preview 42

Preview 42 (app build 46, engine policy 2.0-build11) differs from the description above:

- It removes all private diffusion values. The Philips MR scale values are the only private values that stay. It states for how many images diffusion values are lost, but not if the b-value is public and only the direction is private.

## What differs in Preview 41

Preview 41 (app build 45, engine policy 2.0-build10) differs from the description above:

- Text is read only in the declared character set. A name in another one can stay in a label, and letters can come out wrong.
- Comments, application data and surplus bytes in image data are kept.
- It removes all private diffusion values, and does not say so.
- Output cannot be written to drives formatted as exFAT or FAT32.
- Two files with the same instance UID are called copies without a comparison, and the message can advise to delete one of them.
- Empty files, files of zeros and iCloud placeholders without the suffix `.dcm` or `.dicom` are excluded and only counted.
- UIDs that DICOM defines are replaced, and a shared atlas frame of reference stops the batch. AcquisitionContextSequence is removed.
- A JSON sidecar with a scan option it does not know, or with several joined codes, stops the batch.

## What differs in Preview 40

Preview 40 has policy 2.0-build9. Raw data files with the modality label MR, CT or RTSTRUCT are written there, almost empty, because their content is private data. With any other label they stop the batch as an unsupported type. An output of Preview 40 cannot be checked with `--verify-output` of later versions, because the policy versions differ.

## What differs in Preview 39

Preview 39 (app build 43, engine policy 2.0-build8) differs from the description above:

- It removes all private attributes, the Philips MR scale values included.
- In a big endian file, a number of up to 64 KB that is stored as UN (unknown) is read in the wrong byte order and written as a wrong number.

## What differs in Preview 38

Preview 38 (app build 42, engine policy 2.0-build7) also differs in these points:

- One series in two patient folders does not stop the batch.
- Of the files that refer to a file in another patient folder, only structure sets that refer to its images, their series or their study stop the batch.
- New UIDs are assigned for the whole batch. If files in two patient folders name the same device or the same missing object, the output has the same new UID in both.

## What differs in Preview 37

Preview 37 (app build 41, engine policy 2.0-build6) also differs in these points:

- RT Dose and RT Plan files stop the batch as unsupported types.
- The scan stops at the first file it cannot accept. A file that ends early inside uncompressed image data is accepted, and a DICOMDIR file stops the batch as an unsupported type.
- Short text is kept unless a removal table names the attribute, and binary values are kept.
- Labels are kept as written, including names, record numbers and dates, and cannot be listed.
- Nothing can be left out, and the report does not count image references.
- Public attributes unknown to the dictionary, and stray command, file-meta or directory elements, can pass through.
- In explicit VR files, a number list over 64 KB is removed without a message. This can be a contour with a few thousand points.
- Only identity-bearing values are judged by the dictionary VR as well as the declared VR. A source UID that the file declares under another VR, such as LO, is published unchanged.
- Text in a number attribute (IS or DS) is kept, including a name.
- PatientAge is kept as written.
- Output carries PatientIdentityRemoved `YES` and a different method text; inherited method code sequences stay.
- The self-audit shares more of its logic with the cleaner and has no test against Table E.1-1.
