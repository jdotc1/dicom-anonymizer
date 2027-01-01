# Choices and label review in the app

What the app does with the engine's options for [leaving files out](DATA-HANDLING.md#leaving-files-out)
and for [listing the text that stays](ENGINE-INTERFACE.md). New in
Preview 38.

## Patient folders

- The preview lists every patient folder with a checkbox. An unticked folder is left
  out of the next run. Unticking needs no new check, because a run checks the whole
  batch again before it writes.
- The last check did not accept the files of a folder it left out, so ticking that
  folder starts a new check. While no check can start, its checkbox is disabled.
- A folder in which every single file was left out cannot be ticked by itself.
  Include All Again brings it back.
- With no folder ticked, Anonymize Batch is disabled.
- Raw data files are always left out. The preview and the summary give their number, and
  Include All Again does not apply to them. New in Preview 41. Since Preview 44, MR and CT
  files without an image, such as scanner protocols and documents, are left out and counted
  with them.
- If images lose [diffusion values](DATA-HANDLING.md#diffusion-values) with the private
  attributes, the preview and the summary say for how many. New in Preview 42.
- Since Preview 44, the preview and the summary also say how many Siemens mosaic images lack
  their number of slices, so that converters cannot split them.

## Folder numbers that the files record

New in Preview 44.

- If the files of a patient folder record its number, for example as the patient ID, the
  preview names the folder. The number would be in the output.
- The preview lists these folders first and marks each one Number recorded in files. The note
  names four of them; Copy Numbers beside it copies the numbers of all of them that are ticked,
  one on each line.
- Anonymize Batch then asks first. The answer holds for that one run. It is better to cancel,
  rename the folders with study numbers and check again.
- While a warning about the checked batch is shown, or time intervals are kept, the standing
  explanations are shortened to make room. Notes that the smallest window has no room for
  scroll, before and after a run.

## Time intervals and project key

The card with Clean JSON sidecars holds both. Both are off until chosen, and neither is saved.

- Keep time intervals checks the batch again when it changes. After a run the summary stays
  instead, the notes of the last check are dropped, and the next run checks the batch again.
  Choosing another batch folder turns it off. Check and run get `--keep-intervals`.
- While it is on, the card says before the run that dates are moved by a secret number of days
  for each patient, that times count from the first of each day, and that anyone who knows one
  real date can work out the others.
- The preview and the summary say how many patient folders keep no dates, because they have no
  usable date or an age above 89 could be worked out, and how many dates or times are empty,
  because they are incomplete, not valid or around midnight. The summary also says in how many
  patient folders dates were moved and, without a project key, that another run uses other numbers.
- Fit later batches (project key) takes an existing key with Choose Key… or makes one with
  Create Key…. Files then get the same new UIDs in every batch that uses the key. Keep the key
  private and backed up, never with the output. The card says so under a chosen key before a
  run, if there is no warning or message and time intervals are not kept. The buttons' help and
  the file panels say so before a key is chosen.
- A new key is one line, `DICOM-Anonymizer-Project-Key-1` and 64 hexadecimal digits from 32
  random bytes, in a file that only its owner can read. An existing file is never replaced, also
  not if the save panel was told to.
- The key is kept until Remove or until the app quits, also for other batch folders. Its file
  name stays in view. Only a run gets it, with `--project-key`, so choosing one needs no new
  check, and the app does not read the file.
- A file panel that is answered after a run has started changes nothing: no file is written,
  the run does not get the key, and a note says so.
- If the engine refuses the key, its message is shown. Choose another key or Remove it, then
  Check Again, as after any problem with the batch.
- The summary says if the UIDs were made with the project key.
- If the time steps of a dynamic series are lost because they are stored only as clock times,
  the preview and the summary say for how many images, and without Keep time intervals that
  this option keeps them.

## A batch that was stopped

- If the rest can go on without some files, the message offers to leave them out:
  files of unsupported types, annotated images, and patient folders with other
  problems. Nothing is ticked in advance. Since Preview 44, the choice for annotated
  images also covers screen captures and dose or protocol pages.
- If patient folders are in conflict, for example because one study is in two of them,
  the message names them, and the offer covers all of them. They can only be left out
  together.
- A number offered can be smaller than the number in the message, because only whole
  series are left out by type or annotation.
- A choice takes effect with Leave Out and Check Again. What was left out before
  stays visible, with Include All Again. A type that is being left out is named
  even while the ticked folders have no file of it. Counts are shown only if the last
  check or run had the same choices.
- Show in Finder lists up to ten problem places. It selects the file or folder itself
  if the engine gave its path, and otherwise the patient folder. The engine gives no
  path in which it had to hide something. Paths that lead out of the batch folder are
  ignored. Copy Details adds all places the engine named.
- Choosing or rejecting a batch folder clears all choices. Since Preview 44, if a batch
  or another message is present, an item that is not taken changes nothing, and a note says
  so.
- A drop of several items is not taken: the app says to drop one folder, the one that contains
  the patient folders.
- If a patient folder that was left out is gone, a run stops, because the folder may
  have a new number. Check Again then drops the choice and shows the folders that are
  there, unless the batch folder itself cannot be reached.

## During a run

New in Preview 42.

- Quitting during a run asks first, and says what Cancel says at that moment: a run that is
  stopped publishes nothing, except in its last step, when the batch may still be published.
  Quitting during a check does not ask.
- A drop on the window during a check or run is ignored.
- While a step writes or checks files, the time left in that step is shown after the elapsed
  time, once there is enough to estimate from. It is not the time left for the whole run.
- After a cancelled run the preview stays, and the status line says to check the batch again
  if Anonymize needs that.
- If the engine ends in the middle of its answer during a check, the app says that the answer
  could not be read. A check writes nothing, so it does not speak of output.
- The window cannot be closed during a check or run.
- The Mac does not go to sleep by itself during a check or run. Closing the lid still
  puts it to sleep.
- Since Preview 44, Cancel and Esc ask before they stop a run. A check stops at once.
- Since Preview 44, if the engine has not stopped 15 seconds after Cancel, Force Stop ends
  it. During a run this can leave an incomplete hidden folder, or the batch may still be
  published.
- Since Preview 44, a run stops if the files to be written are no longer the ones that were
  checked, for example because a folder was added. Check Again reads the batch anew. Each
  folder is compared by itself, so ticks can change after the check.

## A run that ends without a result

New in Preview 44.

- If the engine ends before it confirms the result, the app reads the recovery record of the
  run. It says that nothing was written, that the incomplete output was removed, that an
  incomplete hidden folder is left, that the output folder is there and needs review, or that
  it cannot tell.
- Show in Finder opens the folder that such a warning is about, if it is there.
- A notice about an earlier batch is headed Previous batch needs review, unless it names an
  incomplete folder.
- If a staging folder cannot be found any more, the app shows the engine's message with its
  warning about an incomplete folder.
- A warning about an incomplete folder stays when another batch folder or output location
  is chosen or the sidecar setting changes. No check starts while it is open.
- Dismiss… removes a recovery notice after a confirmation. It removes only the app's record,
  never an output folder or an incomplete folder. A record that changed, or whose process
  still runs, is kept.

## The output location

New in Preview 44.

- Without a chosen or remembered location, the output goes beside the batch folder, and
  choosing another batch folder moves it beside that one.
- The last location stays remembered while its disk is away. It is shown as not available
  and is used again when it is back.
- After a problem with the output location, such as too little space, Try Again checks the
  batch again with the same location.

## After a run

- The summary says what was left out, in how many labels a name, number or date was
  replaced, and how many references to images that are not in the output the structure
  sets contain, counted for each structure set.
- Since Preview 44, changing the sidecar setting after a run keeps the summary and the label
  list.
- Review Labels… lists the text labels in the output with their numbers of files and
  patients, and the patient folders of the output in which they occur: up to three numbers,
  then how many more. The search also finds folder numbers, and Copy List includes them; the
  engine sends at most 20 for each label.
- A long list arrives in several parts. The list is offered only if every part arrived.
- The list is held in memory only, until the next check or run or until another batch
  folder is chosen. It is not written to the report.
- If the engine could not list every label, the summary, the list and the copied
  table say so.
- Save Summary… saves the engine's readable account of the batch, with counts and rules and
  no file names or patient numbers, as a text file. It cannot be saved in the batch folder or
  the output folder, because a file added to the output makes its verification fail. The app
  holds the text in memory only, until the next check or run or until another batch folder is chosen.
- The list does not replace looking at the images. Text in pixels, coded values such
  as BodyPartExamined, and numbers are not in it.

## Checks

`scripts/run_app_tests.sh` compiles and runs the checks in `UITests` without opening
a window. `LeaveOutModelTests` feeds invented events to the app's model and measures
that summaries and offers with long paths and folder numbers fit the smallest window, also
with time intervals kept and a project key chosen. It also writes invented project keys.
`LeaveOutEngineTests` runs the model with the real engine on an invented batch.
`EngineEndingTests` feeds stand-in engines and invented events to the
model: runs without a result, warnings that stay, retries, cancelling, folder numbers, the
state of the checked files, a refused project key, the quit question, an answer cut off
during a check and the headings of notices.
`ErrorRecoveryTests` and `WorkflowPolishTests` measure that the window's content fits
the smallest size in light and dark.
