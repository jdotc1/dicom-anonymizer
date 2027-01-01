import SwiftUI
import LumenUI
import AppKit

// Leaving things out, places of problems and the label list, with synthetic events. Starts no engine and shows no window.

private struct LeaveOutCheckFailure: Error { let detail: String }

@MainActor
private struct Fixture {
    let root: URL
    let suite = NSTemporaryDirectory() + "DICOMLeaveOutChecks." + UUID().uuidString
    let model: BatchModel
    var source: URL { root.appendingPathComponent("batch", isDirectory: true) }
    var output: URL { root.appendingPathComponent("output", isDirectory: true) }

    init(folders: [String] = ["00001", "00002", "00010"]) throws {
        let base = ProcessInfo.processInfo.environment["DICOM_TEST_ROOT"].map { URL(fileURLWithPath: $0) } ?? FileManager.default.temporaryDirectory
        root = base.appendingPathComponent(UUID().uuidString, isDirectory: true)
        guard let defaults = UserDefaults(suiteName: suite) else { throw LeaveOutCheckFailure(detail: "preferences") }
        model = BatchModel(defaults: defaults)
        for folder in folders { try FileManager.default.createDirectory(at: source.appendingPathComponent(folder), withIntermediateDirectories: true) }
        try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
        model.source = source; model.outputParent = output
    }
    nonisolated func cleanup() {
        UserDefaults().removePersistentDomain(forName: suite)
        try? FileManager.default.removeItem(at: root)
    }
    /// What the engine sends for a check of folders 00010, 00002 and 00001 with 10, 2 and 1 files.
    func scanEvent(_ folders: [String] = ["00010", "00002", "00001"], leftOut: [String: Any]? = nil) -> [String: Any] {
        var event: [String: Any] = ["event": "scan", "patients": folders.map { ["id": $0, "files": Int($0) ?? 0, "series": 1] as [String: Any] },
                                    "total_files": folders.reduce(0) { $0 + (Int($1) ?? 0) }, "excluded_files": 0]
        event["left_out"] = leftOut
        return event
    }
    func check(_ event: [String: Any]) {
        model.beginRunState(isScan: true, output: nil)
        model.receive(event)
        model.finishRun(code: event["event"] as? String == "error" ? 1 : 0, cancelled: false, isScan: true, output: nil)
    }
    /// What the window's content takes up in the smallest window, in light and dark.
    func sizes() -> [CGSize] {
        [ColorScheme.light, .dark].map { scheme in
            let host = NSHostingController(rootView: BatchView(model: model).content.lumenPaletteRoot(windowChrome: false).environment(\.colorScheme, scheme))
            // At the real height: with less, a long path is measured as one line.
            return host.sizeThatFits(in: BatchView.smallest)
        }
    }
    func run(_ events: [[String: Any]], code: Int32 = 0) {
        let result = output.appendingPathComponent("Anonymized_synthetic", isDirectory: true)
        model.beginRunState(isScan: false, output: result)
        for event in events { model.receive(event) }
        model.finishRun(code: code, cancelled: false, isScan: false, output: result)
    }
}

private func offer(_ unsupported: Int, _ annotated: Int, _ patients: [String], left: Int) -> [String: Any] {
    ["event": "error", "message": "Synthetic problem.", "can_leave_out": ["unsupported": unsupported, "annotated": annotated, "patients": patients, "patients_left": left] as [String: Any],
     "problems": [["kind": "incomplete", "place": "00002/CT/broken.dcm", "files": 1, "patient": "00002", "path": "00002/CT/broken.dcm"],
                  ["kind": "burned_in", "place": "a subfolder of 00010", "files": 3, "patient": "00010"]] as [[String: Any]], "problems_not_listed": 4]
}
@MainActor private let label: [String: Any] = ["attribute": "SeriesDescription", "text": "T2\taxial", "files": 2, "patients": 1]

@MainActor
private let scenarios: [(String, (Fixture, (Bool, String) throws -> Void) throws -> Void)] = [
    ("arguments", { f, require in
        try require(f.model.engineArguments(source: f.source, output: nil) == ["--source", f.source.path, "--scan"], "nothing is left out unasked")
        f.model.setLeaveOut(LeaveOut(unsupported: true, annotated: true, patients: ["00010", "00002"])); f.model.setCleanJSONSidecars(true)
        let choices = ["--leave-out", "unsupported", "--leave-out", "annotated", "--leave-out-patient", "00002", "--leave-out-patient", "00010", "--clean-json-sidecars"]
        try require(f.model.engineArguments(source: f.source, output: nil) == ["--source", f.source.path, "--scan"] + choices, "check")
        try require(f.model.engineArguments(source: f.source, output: f.output) == ["--source", f.source.path, "--destination", f.output.path, "--list-labels"] + choices, "run")
    }),
    ("rowsOfACheck", { f, require in
        f.model.setLeaveOut(LeaveOut(unsupported: true, patients: ["00002"]))
        f.check(f.scanEvent(["00010", "00001"], leftOut: ["patients": [["id": "00002", "files": 2], ["id": "7", "files": 7]], "patient_folders": 2, "files": 21,
                                                         "unsupported_types": ["PT": 8, "SEG": 4], "annotated": 0, "sidecars": 1]))
        try require(f.model.patientRows.map(\.id) == ["00001", "00002", "7", "00010"], "all folders, in the order of the Finder")
        try require(f.model.includedRows.map(\.id) == ["00001", "00010"] && f.model.status == "Ready · 2 patients and 11 DICOM files.", "counts of what is included")
        try require(f.model.canInclude("00002") && !f.model.canInclude("7"), "a folder that lost every file cannot be ticked by itself")
        try require(f.model.leftOutDetail == "2 patient folders, 12 files of unsupported types and 1 JSON sidecar", f.model.leftOutDetail ?? "no detail")
        try require(LeftOut(event: ["annotated": 2, "patient_folders": 1, "unsupported_types": ["PT": 1]]).detail
                    == "1 patient folder, 1 file of an unsupported type and 2 annotated images or screen captures", "annotated images count too")
        f.model.includeAll()
        try require(f.model.busy && f.model.scanning && f.model.appliedLeaveOut == LeaveOut(), "what was left out has to be checked first")
    }),
    ("rawDataIsNoChoice", { f, require in
        let leftOut: [String: Any] = ["patients": [[String: Any]](), "patient_folders": 0, "files": 2, "unsupported_types": [String: Any](), "annotated": 0, "raw_data": 2, "sidecars": 0]
        f.check(f.scanEvent(leftOut: leftOut))
        try require(f.model.rawDataDetail == "2 files without an image, such as raw data", f.model.rawDataDetail ?? "no count")
        f.model.setIncluded("00010", false)
        try require(f.model.rawDataDetail == nil, "the count of another choice")
        f.model.includeAll()
        try require(f.model.leftOutDetail == nil && f.model.canAnonymize, "nothing to include again: \(f.model.leftOutDetail ?? "")")
        f.run([f.scanEvent(leftOut: leftOut), ["event": "complete", "processed": 13, "patients": 3, "left_out": leftOut]])
        try require(f.model.summary?.notes == ["Left out: 2 files without an image, such as raw data."], f.model.summary?.notes.joined(separator: "|") ?? "no summary")
    }),
    ("lostDiffusionIsShown", { f, require in
        var scan = f.scanEvent(); scan["diffusion_values_removed"] = 4
        f.check(scan)
        let note = "Some diffusion values, such as directions, are missing from the output for 4 images: the scanner stored them only as private data that is removed."
        try require(f.model.lostDiffusionNote == note && f.model.canAnonymize, f.model.lostDiffusionNote ?? "no note")
        f.run([scan, ["event": "complete", "processed": 13, "patients": 3, "diffusion_values_removed": 4]])
        try require(f.model.summary?.notes == [note], f.model.summary?.notes.joined(separator: "|") ?? "no summary")
        f.check(f.scanEvent())
        try require(f.model.lostDiffusionNote == nil, "a batch that loses nothing")
    }),
    ("untickingNeedsNoCheck", { f, require in
        f.check(f.scanEvent()); f.model.setIncluded("00010", false)
        try require(!f.model.busy && f.model.canAnonymize && f.model.status == "Ready · 2 patients and 3 DICOM files.", f.model.status)
        try require(f.model.leftOutDetail == "1 patient folder", f.model.leftOutDetail ?? "no detail")
        try require(f.model.engineArguments(source: f.source, output: f.output).suffix(2) == ["--leave-out-patient", "00010"], "passed to the run")
        f.model.setIncluded("00001", false); f.model.setIncluded("00002", false)
        try require(!f.model.canAnonymize && f.model.status == "Choose at least one patient folder.", "nothing ticked")
        f.model.setIncluded("00001", true)
        try require(!f.model.busy && f.model.canAnonymize && f.model.status == "Ready · 1 patient and 1 DICOM file.", f.model.status)
        f.model.includeAll()
        try require(!f.model.busy && f.model.leaveOut == LeaveOut() && f.model.status == "Ready · 3 patients and 13 DICOM files.", "everything was checked before")
    }),
    ("tickingAnUncheckedFolderChecksAgain", { f, require in
        f.model.setLeaveOut(LeaveOut(patients: ["00002"]))
        f.check(f.scanEvent(["00010", "00001"], leftOut: ["patients": [["id": "00002", "files": 2]], "patient_folders": 1, "files": 2]))
        f.model.setIncluded("00002", true)
        try require(f.model.busy && f.model.scanning && f.model.appliedLeaveOut == LeaveOut(), "the folder was never checked")
        f.model.setIncluded("00001", false); f.model.setLeaveOut(LeaveOut(unsupported: true)); f.model.includeAll()
        try require(f.model.leaveOut == LeaveOut(), "no change while busy")
    }),
    ("includeAllChecksWhatWasNeverRead", { f, require in
        for choice in [LeaveOut(unsupported: true), LeaveOut(annotated: true)] {
            let g = try Fixture(); defer { g.cleanup() }
            g.model.setLeaveOut(choice)
            g.check(g.scanEvent(leftOut: ["files": 1]))
            try require(g.model.canAnonymize && g.model.canIncludeAll, "ready")
            g.model.includeAll()
            try require(g.model.busy && g.model.scanning && g.model.appliedLeaveOut == LeaveOut(), "files that were left out have to be checked first")
        }
    }),
    ("wordsOfAnOffer", { f, require in
        let one = LeaveOutOffer(unsupported: 1, annotated: 1, patients: ["00002"], patientsLeft: 1).choices
        try require(one.map(\.title) == ["Leave out 1 file of an unsupported type", "Leave out images with burned-in text or overlays, and screen captures (1 file)",
                                         "Leave out 1 patient folder with other problems; 1 remains. Folders: 00002."], one.map(\.title).joined(separator: "|"))
        try require(one.map(\.part) == [.unsupported, .annotated, .folders(["00002"])], "each checkbox stands for its own words")
        let many = LeaveOutOffer(patients: ["1", "2", "3", "4", "5", "6"], patientsLeft: 2).choices
        try require(many.map(\.title) == ["Leave out 6 patient folders with problems; 2 remain. Folders: 1, 2, 3, 4 and 2 more."], many.map(\.title).joined(separator: "|"))
        var chosen = LeaveOut(patients: ["00010"])
        for choice in one {
            try require(!chosen.contains(choice.part), "not ticked yet")
            chosen = chosen.setting(choice.part, true)
            try require(chosen.contains(choice.part), "ticked")
        }
        try require(chosen == LeaveOut(unsupported: true, annotated: true, patients: ["00002", "00010"]), "all together")
        try require(chosen.detail == "files of unsupported types, annotated images or screen captures and 2 patient folders", chosen.detail ?? "no detail")
        for choice in one { chosen = chosen.setting(choice.part, false) }
        try require(chosen == LeaveOut(patients: ["00010"]), "other choices stay")
    }),
    ("anOfferEndsWithItsProblem", { f, require in
        f.check(offer(3, 2, ["00002"], left: 2))
        let message = f.model.errorMessage
        f.model.selectSource(f.root.appendingPathComponent("missing"))
        try require(f.model.errorMessage == message && f.model.leaveOutOffer != nil && f.model.selectionNote != nil, "an item that is no folder changes nothing")
        f.model.selectSource(f.source)
        try require(f.model.leaveOutOffer == nil && f.model.problemPlaces.isEmpty && f.model.selectionNote == nil, "nothing of the earlier batch stays")
    }),
    ("noChoiceThatCannotBeChecked", { f, require in
        f.model.setLeaveOut(LeaveOut(patients: ["00002"]))
        let events: [[String: Any]] = [f.scanEvent(["00010", "00001"], leftOut: ["patients": [["id": "00002", "files": 2]], "patient_folders": 1, "files": 2]),
                                       ["event": "complete", "processed": 11, "patients": 2]]
        f.check(events[0]); f.run(events); f.model.openReport()
        try require(f.model.problem == .report && !f.model.canScan, "the report of a completed run is missing")
        f.model.setIncluded("00002", true); f.model.includeAll()
        try require(!f.model.busy && f.model.leaveOut.patients == ["00002"] && !f.model.canInclude("00002") && !f.model.canIncludeAll, "the row would say left out and the next run would include it")
        f.model.setIncluded("00010", false); f.model.setIncluded("00010", true)
        try require(f.model.leaveOut.patients == ["00002"] && f.model.canAnonymize, "a checked folder can still change")
        f.model.dismissReportProblem(); f.model.setIncluded("00002", true)
        try require(f.model.busy && f.model.scanning, "checked as soon as that is possible")
    }),
    ("choicesAfterAProblem", { f, require in
        f.check(offer(3, 2, ["00002"], left: 2))
        try require(f.model.leaveOutOffer == LeaveOutOffer(unsupported: 3, annotated: 2, patients: ["00002"], patientsLeft: 2), "offer")
        try require(f.model.recoveryTitle == "Check Again" && !f.model.canAnonymize, "nothing is chosen for the user")
        f.model.setLeaveOut(LeaveOut(unsupported: true, patients: ["00002"]))
        try require(f.model.recoveryTitle == "Leave Out and Check Again" && !f.model.busy, "takes effect with the next check")
        f.model.scan()
        try require(f.model.busy && f.model.appliedLeaveOut == f.model.leaveOut && f.model.leaveOutOffer == nil && f.model.problemPlaces.isEmpty, "check again")
    }),
    ("offersThatHelpNobody", { f, require in
        f.check(offer(0, 0, ["00001", "00002"], left: 0))
        try require(f.model.leaveOutOffer == nil, "no folder would remain")
        f.check(offer(2, 0, ["00001"], left: 0))
        try require(f.model.leaveOutOffer?.patients == [] && f.model.leaveOutOffer?.unsupported == 2, "only what helps")
        f.check(["event": "error", "message": "Synthetic problem."])
        try require(f.model.leaveOutOffer == nil && f.model.problemPlaces.isEmpty, "older engines send no offer")
    }),
    ("placesInTheFinder", { f, require in
        let file = f.source.appendingPathComponent("00002/CT/broken.dcm")
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("synthetic".utf8).write(to: file)
        f.check(offer(0, 3, ["00002"], left: 2))
        let places = f.model.problemPlaces
        try require(places.map(\.text) == ["00002/CT/broken.dcm", "a subfolder of 00010 (3 files)"], "texts")
        try require(f.model.location(of: places[0])?.path == file.path, "the file itself")
        try require(f.model.location(of: places[1])?.path == f.source.appendingPathComponent("00010").path, "the patient folder if the path is not given")
        try FileManager.default.removeItem(at: file)
        try require(f.model.location(of: places[0])?.path == file.deletingLastPathComponent().path, "the nearest folder that still exists")
        for path in ["../elsewhere", "00002/../../elsewhere", "/etc", "00002//CT", "./00002", ""] {
            try require(f.model.location(of: ProblemPlace(id: 0, kind: "", place: "x", files: 1, patient: "00002", path: path)) == nil, "never outside the batch: " + path)
        }
        let details = f.model.errorDetails(version: "0", build: "0") ?? ""
        try require(details.contains("• a subfolder of 00010 (3 files): burned in") && details.contains("• 4 more places not listed"), details)
    }),
    ("aRunKeepsTheRows", { f, require in
        f.check(f.scanEvent(["00010", "00002", "00001", "00005"])); f.model.setIncluded("00010", false)
        f.model.beginRunState(isScan: false, output: f.output)
        f.model.receive(f.scanEvent(["00002", "00001"], leftOut: ["patients": [["id": "00010", "files": 10]], "patient_folders": 1, "files": 12, "unsupported_types": ["PT": 2]]))
        try require(f.model.patientRows.map(\.id) == ["00001", "00002", "00010"] && f.model.patientRows[2].series == 1, "the row of the last check")
        try require(f.model.total == 3 && f.model.includedRows.map(\.id) == ["00001", "00002"], "counts of the run, without a folder that is gone")
        try require(f.model.leftOutDetail == "1 patient folder and 2 files of unsupported types", f.model.leftOutDetail ?? "no detail")
        f.model.finishRun(code: 1, cancelled: false, isScan: false, output: f.output)
    }),
    ("completion", { f, require in
        f.check(f.scanEvent())
        f.run([f.scanEvent(), ["event": "kept_labels", "labels": [label], "complete": true],
               ["event": "complete", "processed": 13, "total_files": 13, "patients": 3, "excluded_files": 0, "masked_labels": 1,
                "rtstruct_image_references": ["in_output": 5, "not_in_output": 2, "in_other_patient": 0],
                "left_out": ["patient_folders": 0, "files": 1, "unsupported_types": ["PT": 1], "annotated": 0, "sidecars": 0] as [String: Any]]])
        let summary = f.model.summary
        try require(summary?.notes == ["Left out: 1 file of an unsupported type.", "Names, numbers or dates were replaced in 1 label.",
                                       "Structure sets contain 2 references to images that are not in the output."], summary?.notes.joined(separator: "|") ?? "no summary")
        try require(f.model.keptLabels?.labels.count == 1 && f.model.keptLabels?.complete == true && f.model.keptLabels?.warning == nil, "labels")
        try require(f.model.keptLabels?.table == "Attribute\tText\tFiles\tPatients\tFolders\nSeriesDescription\tT2 axial\t2\t1\t\n", "a tab in a label does not shift the columns")
        try require(f.model.keptLabels?.matching("").count == 1 && f.model.keptLabels?.matching("AXIAL").count == 1
                    && f.model.keptLabels?.matching("seriesdesc").count == 1 && f.model.keptLabels?.matching("knee").count == 0, "search in both columns")
        f.model.beginRunState(isScan: true, output: nil)
        try require(f.model.keptLabels == nil, "a new check drops the labels")
    }),
    ("aPlainCompletion", { f, require in
        f.model.setLeaveOut(LeaveOut(unsupported: true))
        f.check(f.scanEvent(leftOut: ["files": 0]))
        f.run([f.scanEvent(leftOut: ["files": 0]), ["event": "complete", "processed": 13, "patients": 3, "left_out": ["files": 0]]])
        try require(f.model.summary != nil && f.model.summary?.notes == [], "nothing was left out, replaced or missing")
        try require(f.model.leftOutDetail == "files of unsupported types" && f.model.canIncludeAll, "a choice stays visible as long as the next run uses it")
    }),
    ("labelsOnlyOfACompletedRun", { f, require in
        let list: [String: Any] = ["event": "kept_labels", "labels": [label], "complete": true]
        f.check(f.scanEvent()); f.model.receive(list)
        try require(f.model.keptLabels == nil, "not after a check")
        f.run([f.scanEvent(), list, ["event": "error", "message": "Synthetic problem."]], code: 1)
        try require(f.model.keptLabels == nil && f.model.summary == nil, "not after a failed run")
        f.model.beginRunState(isScan: false, output: f.output); f.model.receive(f.scanEvent()); f.model.cancel(); f.model.receive(list)
        f.model.finishRun(code: 130, cancelled: true, isScan: false, output: f.output)
        try require(f.model.keptLabels == nil && f.model.summary == nil, "not after a cancelled run")
        f.model.beginRunState(isScan: false, output: f.output); f.model.receive(f.scanEvent()); f.model.cancel()
        f.model.receive(list); f.model.receive(["event": "complete", "processed": 13, "patients": 3])
        f.model.finishRun(code: 0, cancelled: true, isScan: false, output: f.output)
        try require(f.model.summary != nil && f.model.keptLabels?.labels.count == 1, "Cancel came after the output was published")
    }),
    ("incompleteLabels", { f, require in
        for list: [String: Any] in [["labels": [label], "complete": false], ["labels": [label]], ["labels": [label, ["attribute": "ROIName"]], "complete": true]] {
            let kept = KeptLabels(event: list)
            try require(kept.labels.count == 1 && !kept.complete && kept.table.hasPrefix("Incomplete: only 1 label "), "says so, also in the copied table")
        }
    }),
    ("anotherFolderClearsTheChoices", { f, require in
        f.check(f.scanEvent()); f.model.setIncluded("00010", false)
        f.model.selectSource(f.root.appendingPathComponent("missing"))
        try require(f.model.leaveOut.patients == ["00010"] && f.model.patientRows.count == 3, "a rejected item keeps the batch and its choices")
        let g = try Fixture(); defer { g.cleanup() }
        g.check(g.scanEvent()); g.model.setIncluded("00010", false)
        g.model.selectSource(f.source)
        try require(g.model.busy && g.model.leaveOut == LeaveOut() && g.model.appliedLeaveOut == LeaveOut(), "accepted folder")
    }),
    ("removedFoldersAreForgotten", { f, require in
        f.model.setLeaveOut(LeaveOut(annotated: true, patients: ["00002", "00099"]))
        f.check(f.scanEvent(["00001"], leftOut: ["patients": [["id": "00002", "files": 2]], "patient_folders": 1, "files": 2]))
        f.model.scan()
        try require(f.model.busy && f.model.appliedLeaveOut == LeaveOut(annotated: true, patients: ["00002"]), "the engine stops at a folder that is not there")
        try require(f.model.patientRows.isEmpty, "the rows of the last check are gone")
    }),
    ("aRunStopsAtARemovedFolder", { f, require in
        f.check(f.scanEvent())
        f.model.setIncluded("00002", false)
        try FileManager.default.moveItem(at: f.source.appendingPathComponent("00002"), to: f.source.appendingPathComponent("00003"))
        f.model.anonymize()
        try require(f.model.busy && !f.model.scanning && f.model.appliedLeaveOut.patients == ["00002"], "the folder has a new number, so the engine has to stop the run")
    }),
    ("choicesSurviveAMissingVolume", { f, require in
        f.model.setLeaveOut(LeaveOut(patients: ["00002"]))
        f.model.source = f.root.appendingPathComponent("disconnected", isDirectory: true)
        f.model.scan()
        try require(f.model.leaveOut.patients == ["00002"], "an unreachable batch says nothing about its folders")
    }),
    ("aChoiceStaysVisible", { f, require in
        for (choice, words) in [(LeaveOut(unsupported: true), "files of unsupported types"), (LeaveOut(annotated: true), "annotated images or screen captures")] {
            f.model.setLeaveOut(choice)
            f.check(f.scanEvent(leftOut: ["files": 1, "unsupported_types": choice.unsupported ? ["PT": 1] : [:], "annotated": choice.annotated ? 1 : 0]))
            f.model.setIncluded("00001", false)
            // The only file of that type lies in the folder that this run leaves out as a whole.
            let event = f.scanEvent(["00010", "00002"], leftOut: ["patients": [["id": "00001", "files": 2]], "patient_folders": 1, "files": 2])
            f.run([event, ["event": "complete", "processed": 12, "patients": 2, "left_out": ["patient_folders": 1, "files": 2]]])
            f.model.setIncluded("00001", true)
            try require(!f.model.busy && f.model.canAnonymize && f.model.leftOutDetail == words && f.model.canIncludeAll,
                        "the next run leaves a file of a ticked folder out: " + (f.model.leftOutDetail ?? "no detail"))
            try require(f.model.engineArguments(source: f.source, output: f.output).suffix(2) == choice.arguments[...], "passed to the run")
        }
    }),
    ("countsBelongToTheirChoices", { f, require in
        f.check(f.scanEvent()); f.model.setIncluded("00010", false)
        let leftOut: [String: Any] = ["patients": [["id": "00010", "files": 10]], "patient_folders": 1, "files": 10, "sidecars": 1]
        f.run([f.scanEvent(["00002", "00001"], leftOut: leftOut), ["event": "complete", "processed": 3, "patients": 2, "left_out": leftOut]])
        try require(f.model.leftOutDetail == "1 patient folder and 1 JSON sidecar", f.model.leftOutDetail ?? "no detail")
        f.model.includeAll()
        try require(!f.model.busy && f.model.leaveOut == LeaveOut() && f.model.leftOutDetail == nil, "the next run includes the sidecar: " + (f.model.leftOutDetail ?? ""))
    }),
    ("anOpenErrorKeepsItsStatus", { f, require in
        f.check(f.scanEvent())
        f.model.outputParent = f.root.appendingPathComponent("missing", isDirectory: true)
        f.model.anonymize()
        let status = f.model.status
        try require(f.model.problem == .output && f.model.errorMessage != nil && !status.hasPrefix("Ready"), status)
        f.model.setIncluded("00010", false)
        try require(f.model.status == status && f.model.leaveOut.patients == ["00010"], f.model.status)
        f.model.includeAll()
        try require(f.model.status == status, f.model.status)
    }),
    ("theSmallestWindowIsEnough", { f, require in
        @MainActor func fits(_ state: String) throws {
            for size in f.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "\(state): \(size)") }
        }
        let long = "/Synthetic/" + String(repeating: "Long folder name ", count: 12)
        f.model.source = nil; f.model.outputParent = URL(fileURLWithPath: long)
        f.model.setCleanJSONSidecars(true)
        try fits("start")
        f.model.source = f.source
        f.model.setLeaveOut(LeaveOut(unsupported: true, annotated: true, patients: ["00002"]))
        let leftOut: [String: Any] = ["patients": [["id": "00002", "files": 2]], "patient_folders": 1, "files": 5000, "unsupported_types": ["PT": 3000], "annotated": 1998, "sidecars": 1200]
        var scan = f.scanEvent(["00010", "00001"], leftOut: leftOut); scan["excluded_files"] = 3; scan["sidecar_files"] = 8
        f.check(scan)
        f.model.source = URL(fileURLWithPath: long); f.model.outputParent = URL(fileURLWithPath: long)
        try fits("ready")
        f.model.beginRunState(isScan: false, output: f.output); f.model.receive(scan)
        f.model.receive(["event": "progress", "processed": 6, "total_files": 11, "patient_id": "00001"])
        try fits("running")
        f.model.finishRun(code: 130, cancelled: true, isScan: false, output: f.output)
        try fits("cancelled")
        f.run([scan, ["event": "kept_labels", "labels": [label]],
               ["event": "complete", "processed": 11, "patients": 2, "masked_labels": 2, "rtstruct_image_references": ["not_in_output": 14], "left_out": leftOut,
                "sidecars": 8, "audited_sidecars": 8]])
        try require(f.model.summary?.notes.count == 3 && f.model.keptLabels?.complete == false, "everything there is to say")
        try fits("completed")
        f.model.source = f.source
        f.model.setLeaveOut(LeaveOut(patients: ["00002"]))
        for digits in [5, 16, 64] {
            var event = offer(3, 2, (1...9).map { String(repeating: "7", count: digits - 1) + String($0) }, left: 31)
            event["message"] = String(repeating: "• 00002/CT/broken.dcm: this file ends early.\n", count: 40)
            f.check(event)
            f.model.outputParent = URL(fileURLWithPath: long)
            try fits("offer with \(digits) digits")
        }
    }),
    ("keepingTimeIntervals", { f, require in
        try require(!f.model.keepIntervals && !f.model.engineArguments(source: f.source, output: f.output).contains("--keep-intervals"), "off unless chosen")
        f.check(f.scanEvent()); f.model.setKeepIntervals(true)
        try require(f.model.keepIntervals && f.model.busy && f.model.scanning && !f.model.ready, "the batch is checked again")
        try require(f.model.engineArguments(source: f.source, output: nil) == ["--source", f.source.path, "--scan", "--keep-intervals"], "check")
        try require(f.model.engineArguments(source: f.source, output: f.output).last == "--keep-intervals", "run")
        f.model.setKeepIntervals(false)
        try require(f.model.keepIntervals, "no change while busy")
        f.model.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        let other = f.root.appendingPathComponent("other", isDirectory: true)
        try FileManager.default.createDirectory(at: other, withIntermediateDirectories: true)
        f.model.selectSource(other)
        try require(!f.model.keepIntervals && f.model.busy, "another batch starts without it")
        let g = try Fixture(); defer { g.cleanup() }
        g.model.source = nil; g.model.setKeepIntervals(true); g.model.selectSource(g.source)
        try require(g.model.keepIntervals, "chosen before the first batch")
    }),
    ("theProjectKeyGoesToTheRunOnly", { f, require in
        let key = f.root.appendingPathComponent("key.txt")
        f.check(f.scanEvent()); f.model.useProjectKey(key)
        try require(!f.model.busy && f.model.canAnonymize, "no new check: a check makes no UIDs")
        try require(f.model.engineArguments(source: f.source, output: nil) == ["--source", f.source.path, "--scan"], "check")
        try require(f.model.engineArguments(source: f.source, output: f.output).suffix(2) == ["--project-key", key.path], "run")
        f.model.selectSource(f.source)
        try require(f.model.projectKey == key, "one key serves many batches")
        f.model.removeProjectKey()
        try require(f.model.projectKey == key, "no change while busy")
        f.model.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        f.model.removeProjectKey()
        try require(f.model.projectKey == nil && !f.model.engineArguments(source: f.source, output: f.output).contains("--project-key"), "removed")
    }),
    ("creatingAProjectKey", { f, require in
        let first = f.root.appendingPathComponent("first.txt"), second = f.root.appendingPathComponent("second.txt")
        var lines: [String] = []
        for url in [first, second] {
            f.model.createProjectKey(at: url)
            let line = try String(contentsOf: url, encoding: .utf8)
            try require(line.range(of: "^DICOM-Anonymizer-Project-Key-1 [0-9a-f]{64}\n$", options: .regularExpression) == line.startIndex..<line.endIndex && line.utf8.count == 96, "one line")
            try require((try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? NSNumber)?.intValue == 0o600, "owner only")
            try require(f.model.projectKey?.path == url.path && f.model.projectKeyNote == nil, "in use")
            lines.append(line)
        }
        try require(lines[0] != lines[1], "random")
        f.model.createProjectKey(at: first)
        try require(f.model.projectKeyNote == "An existing key must not be overwritten. Choose a new file name.", f.model.projectKeyNote ?? "no note")
        try require(try String(contentsOf: first, encoding: .utf8) == lines[0] && f.model.projectKey?.path == second.path, "left as it was")
        let link = f.root.appendingPathComponent("link.txt"), target = f.root.appendingPathComponent("target.txt")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: target)
        f.model.createProjectKey(at: link)
        try require(f.model.projectKeyNote != nil && !FileManager.default.fileExists(atPath: target.path), "no link is followed")
        f.model.createProjectKey(at: f.root.appendingPathComponent("missing/key.txt"))
        try require(f.model.projectKeyNote == "The key file could not be created. Choose another location.", f.model.projectKeyNote ?? "no note")
        f.model.useProjectKey(first)
        try require(f.model.projectKeyNote == nil, "a note ends with the next choice")
    }),
    ("notesOfKeptIntervals", { f, require in
        f.model.source = nil; f.model.setKeepIntervals(true); f.model.source = f.source
        @MainActor func events(_ moved: Int, _ not: Int, _ values: Int, key: Bool = false) -> [[String: Any]] {
            let intervals = ["folders_moved": moved, "folders_not_moved": not, "values_not_kept": values]
            var scan = f.scanEvent(); scan["time_intervals"] = intervals
            return [scan, ["event": "complete", "processed": 13, "patients": 3, "time_intervals": intervals, "project_key": key]]
        }
        f.check(events(6, 3, 12)[0])
        try require(f.model.previewWarnings == ["3 patient folders will keep no dates (no usable date, or an age above 89 could be worked out).",
                                                "12 dates or times will be empty (incomplete, not valid, or around midnight)."], f.model.previewWarnings.joined(separator: "|"))
        f.check(events(1, 1, 1)[0])
        try require(f.model.previewWarnings == ["1 patient folder will keep no dates (no usable date, or an age above 89 could be worked out).",
                                                "1 date or time will be empty (incomplete, not valid, or around midnight)."], f.model.previewWarnings.joined(separator: "|"))
        f.run(events(6, 3, 12))
        try require(f.model.summary?.notes == ["Dates were moved in 6 patient folders. Process later scans together with the earlier ones, or use a project key; another run uses other numbers.",
                                               "3 patient folders kept no dates (no usable date, or an age above 89 could be worked out).",
                                               "12 dates or times were left empty (incomplete, not valid, or around midnight)."], f.model.summary?.notes.joined(separator: "|") ?? "no summary")
        f.run(events(1, 1, 1, key: true))
        try require(f.model.summary?.notes == ["Dates were moved in 1 patient folder.",
                                               "1 patient folder kept no dates (no usable date, or an age above 89 could be worked out).",
                                               "1 date or time was left empty (incomplete, not valid, or around midnight).",
                                               "UIDs were made with your project key."], f.model.summary?.notes.joined(separator: "|") ?? "no summary")
        f.run(events(0, 0, 0))
        try require(f.model.summary?.notes == [] && f.model.previewWarnings == [], "nothing to say")
    }),
    ("theIntervalLineStaysInView", { f, require in
        try require(!f.model.showsIntervalWarning, "off")
        f.model.source = nil; f.model.setKeepIntervals(true); f.model.source = f.source
        try require(f.model.showsIntervalWarning, "before a batch")
        var scan = f.scanEvent(); scan["record_numbers"] = ["patients": ["00001"]]; scan["diffusion_values_removed"] = 4
        f.check(scan)
        try require(f.model.showsIntervalWarning && f.model.needsRoomForWarnings, "also with warnings")
        f.model.beginRunState(isScan: false, output: f.output)
        try require(!f.model.showsIntervalWarning, "not during a run")
        f.model.receive(f.scanEvent()); f.model.receive(["event": "complete", "processed": 13, "patients": 3])
        f.model.finishRun(code: 0, cancelled: false, isScan: false, output: f.output)
        try require(f.model.summary != nil && f.model.canAnonymize && f.model.showsIntervalWarning, "the next run moves the dates too")
        f.model.setKeepIntervals(false)
        try require(f.model.summary != nil && !f.model.busy, "a finished run keeps its summary")
        f.run([f.scanEvent(), ["event": "complete", "processed": 13, "patients": 3]])
        f.model.setKeepIntervals(true)
        try require(f.model.showsIntervalWarning, "chosen after a run without it: the next run has to show it")
    }),
    ("lostTimeSteps", { f, require in
        var scan = f.scanEvent(); scan["time_steps_removed"] = 120
        let complete: [String: Any] = ["event": "complete", "processed": 13, "patients": 3, "time_steps_removed": 120]
        let before = "The time steps of a dynamic series will be lost for 120 images, because they are stored only as clock times."
        let after = "The time steps of a dynamic series were lost for 120 images, because they were stored only as clock times."
        f.check(scan)
        try require(f.model.previewWarnings == [before + " Keep time intervals to keep them."], f.model.previewWarnings.joined(separator: "|"))
        f.run([scan, complete])
        try require(f.model.summary?.notes == [after + " Keep time intervals to keep them."], f.model.summary?.notes.joined(separator: "|") ?? "no summary")
        f.model.setKeepIntervals(true)
        f.model.source = nil; f.model.summary = nil; f.model.source = f.source
        f.check(scan)
        try require(f.model.previewWarnings == [before], f.model.previewWarnings.joined(separator: "|"))
        f.run([scan, complete])
        try require(f.model.summary?.notes == [after], f.model.summary?.notes.joined(separator: "|") ?? "no summary")
        try require(timeStepsNote(1, past: false, keptIntervals: true)?.contains("for 1 image,") == true && timeStepsNote(0, past: false, keptIntervals: false) == nil, "counts")
    }),
    ("notesOfTheOtherSettingDoNotStay", { f, require in
        for enabled in [true, false] {
            f.model.source = nil; f.model.summary = nil; f.model.setKeepIntervals(!enabled); f.model.source = f.source
            var scan = f.scanEvent()
            scan["time_intervals"] = ["folders_moved": 6, "folders_not_moved": 3, "values_not_kept": 12]; scan["time_steps_removed"] = 120
            f.check(scan)
            f.run([scan, ["event": "complete", "processed": 13, "patients": 3]])
            try require(!f.model.previewWarnings.isEmpty, "notes of the checked batch")
            f.model.setKeepIntervals(enabled)
            try require(f.model.summary != nil && f.model.previewWarnings == [], "after \(enabled), summary \(f.model.summary != nil): " + f.model.previewWarnings.joined(separator: "|"))
            // A run that is cancelled before the engine's first message.
            f.model.summary = nil; f.model.beginRunState(isScan: false, output: f.output)
            f.model.finishRun(code: 130, cancelled: true, isScan: false, output: f.output)
            try require(f.model.canAnonymize && f.model.previewWarnings == [], "cancelled \(enabled), ready \(f.model.ready): " + f.model.previewWarnings.joined(separator: "|"))
        }
    }),
    ("aKeyPanelAnsweredLate", { f, require in
        let chosen = f.root.appendingPathComponent("chosen.txt"), made = f.root.appendingPathComponent("made.txt")
        f.model.beginRunState(isScan: true, output: nil)
        f.model.createProjectKey(at: made)
        try require(f.model.projectKey?.path == made.path && f.model.projectKeyNote == nil, "a check takes no key, so it is taken")
        f.model.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        f.model.removeProjectKey(); try FileManager.default.removeItem(at: made)
        f.check(f.scanEvent()); f.model.beginRunState(isScan: false, output: f.output)
        f.model.useProjectKey(chosen)
        try require(f.model.projectKey == nil && f.model.projectKeyNote == "A run had started, so the chosen key was not taken and the run does not use it.", f.model.projectKeyNote ?? "no note")
        f.model.createProjectKey(at: made)
        try require(f.model.projectKey == nil && !FileManager.default.fileExists(atPath: made.path)
                    && f.model.projectKeyNote == "A run had started, so no key file was written and the run does not use a new key.", f.model.projectKeyNote ?? "no note")
        for size in f.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "the note during a run: \(size)") }
        f.model.receive(f.scanEvent()); f.model.receive(["event": "complete", "processed": 13, "patients": 3])
        f.model.finishRun(code: 0, cancelled: false, isScan: false, output: f.output)
        for size in f.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "the note after the run: \(size)") }
    }),
    ("theWarningsAreInTheViews", { f, require in
        @MainActor func height<V: View>(_ view: V) -> CGFloat {
            NSHostingController(rootView: view.fixedSize(horizontal: false, vertical: true).frame(width: 660))
                .sizeThatFits(in: CGSize(width: 660, height: 10000)).height
        }
        f.check(f.scanEvent())
        let plain = height(PatientPreview(model: f.model))
        var scan = f.scanEvent(); scan["time_steps_removed"] = 30000; scan["mosaics_without_count"] = 30000
        f.check(scan)
        let warned = height(PatientPreview(model: f.model))
        try require(warned - plain > 20, "the warnings take room: \(plain) \(warned)")
        f.model.source = nil; f.model.setKeepIntervals(true); f.model.source = f.source
        let ready = height(BatchOptions(model: f.model))
        f.model.beginRunState(isScan: false, output: f.output)         // the same card without the line
        let running = height(BatchOptions(model: f.model))
        try require(ready - running > 10, "the interval line takes room: \(running) \(ready)")
    }),
    ("theSmallestWindowHoldsBothOptions", { f, require in
        @MainActor func fits(_ state: String) throws {
            for size in f.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "\(state): \(size)") }
        }
        let long = "/Synthetic/" + String(repeating: "Long folder name ", count: 12)
        f.model.source = nil; f.model.setKeepIntervals(true); f.model.setCleanJSONSidecars(true)
        f.model.useProjectKey(URL(fileURLWithPath: long + "/" + String(repeating: "key ", count: 30) + ".txt"))
        f.model.outputParent = URL(fileURLWithPath: long)
        try fits("start")
        f.model.source = f.source
        let leftOut: [String: Any] = ["patients": [["id": "00002", "files": 2]], "patient_folders": 1, "files": 5000, "unsupported_types": ["PT": 3000], "annotated": 1998, "raw_data": 2, "sidecars": 1200]
        let intervals = ["folders_moved": 30000, "folders_not_moved": 30000, "values_not_kept": 30000]
        var scan = f.scanEvent(["00010", "00001"], leftOut: leftOut)
        scan.merge(["excluded_files": 3, "sidecar_files": 8, "diffusion_values_removed": 30000, "mosaics_without_count": 30000, "time_steps_removed": 30000,
                    "time_intervals": intervals, "record_numbers": ["patients": [String(repeating: "7", count: 64), "00001", "00010"]]]) { _, new in new }
        f.model.setLeaveOut(LeaveOut(patients: ["00002"]))
        f.check(scan)
        f.model.source = URL(fileURLWithPath: long); f.model.outputParent = URL(fileURLWithPath: long)
        try require(f.model.previewWarnings.count == 6, "everything there is to warn of")
        try fits("ready with every warning")
        f.model.createProjectKey(at: URL(fileURLWithPath: long + "/missing"))
        f.model.useProjectKey(f.root.appendingPathComponent("key.txt"))
        f.run([scan, ["event": "kept_labels", "labels": [label]],
               ["event": "complete", "processed": 11, "patients": 2, "masked_labels": 2, "rtstruct_image_references": ["not_in_output": 14], "left_out": leftOut,
                "diffusion_values_removed": 30000, "mosaics_without_count": 30000, "time_steps_removed": 30000, "time_intervals": intervals, "project_key": true]])
        try require(f.model.summary?.notes.count == 10, f.model.summary?.notes.joined(separator: "|") ?? "no summary")
        try fits("completed with every note")
        f.model.source = f.source; f.model.summary = nil
        f.model.createProjectKey(at: f.root.appendingPathComponent("missing/key.txt"))
        var event = offer(3, 2, (1...9).map { String(repeating: "7", count: 63) + String($0) }, left: 31)
        event["message"] = String(repeating: "• 00002/CT/broken.dcm: this file ends early.\n", count: 40)
        f.check(event)
        f.model.outputParent = URL(fileURLWithPath: long)
        try fits("offer with both options")
        // Without intervals and warnings the key is explained.
        for (name, noteWanted) in [("no batch", false), ("a key that could not be made", true), ("ready", false)] {
            let g = try Fixture(); defer { g.cleanup() }
            g.model.source = nil; g.model.setCleanJSONSidecars(true)
            g.model.useProjectKey(URL(fileURLWithPath: long + "/key.txt"))
            if noteWanted { g.model.createProjectKey(at: g.root.appendingPathComponent("missing/key.txt")) }
            if name == "ready" {
                g.model.source = g.source
                g.check(g.scanEvent(leftOut: ["files": 2, "raw_data": 2, "sidecars": 1]))
                g.model.source = URL(fileURLWithPath: long); g.model.outputParent = URL(fileURLWithPath: long)
            }
            try require(!g.model.busy && !g.model.keepIntervals && g.model.projectKey != nil && g.model.showsExplanations
                        && (g.model.projectKeyNote != nil) == noteWanted, "the state to measure: " + name)
            for size in g.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "the explained key, \(name): \(size)") }
            if name == "ready" {
                var event = offer(3, 2, (1...9).map { String(repeating: "7", count: 63) + String($0) }, left: 31)
                event["message"] = String(repeating: "• 00002/CT/broken.dcm: this file ends early.\n", count: 40)
                g.model.source = g.source; g.check(event); g.model.outputParent = URL(fileURLWithPath: long)
                for size in g.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "an offer with a key and no intervals: \(size)") }
            }
        }
    }),
    ("aCancelledRunHasToBeChecked", { f, require in
        f.check(f.scanEvent())
        f.model.beginRunState(isScan: false, output: f.output); f.model.receive(f.scanEvent()); f.model.cancel()
        f.model.receive(["event": "error", "message": "Cancelled.", "cancelled": true])
        f.model.finishRun(code: 130, cancelled: true, isScan: false, output: f.output)
        try require(f.model.status == "Cancelled. No completed batch was published. Check the batch again to continue." && f.model.patientRows.count == 3, f.model.status)
        f.model.setIncluded("00010", false); f.model.setIncluded("00010", true)
        try require(!f.model.canAnonymize && f.model.canScan && f.model.status == "Check the batch again to continue.", f.model.status)
    }),
    ("aCancelBeforeAnyAnswerKeepsTheCheck", { f, require in
        f.check(f.scanEvent())
        f.model.beginRunState(isScan: false, output: f.output); f.model.cancel()
        f.model.finishRun(code: 130, cancelled: true, isScan: false, output: f.output)
        try require(f.model.status == "Cancelled. No completed batch was published." && f.model.canAnonymize, "Anonymize works, so nothing is asked for: " + f.model.status)
    }),
    ("recordedFoldersAreFoundAndCopied", { f, require in
        var scan = f.scanEvent()
        scan["record_numbers"] = ["patients": ["00002", "00010"]]
        f.check(scan)
        try require(f.model.previewRows.map(\.id) == ["00002", "00010", "00001"] && f.model.patientRows.map(\.id) == ["00001", "00002", "00010"], "listed first")
        try require(f.model.isRecordNumber("00010") && !f.model.isRecordNumber("00001") && f.model.recordNumberList == "00002\n00010", f.model.recordNumberList)
        f.model.setIncluded("00002", false)
        try require(f.model.recordNumberList == "00010" && f.model.previewRows.map(\.id).first == "00002", "the list is that of the note")
        let many = (1...40).map { String(format: "1000%03d", $0) }
        f.check(["event": "scan", "patients": many.map { ["id": $0, "files": 1, "series": 1] as [String: Any] }, "total_files": 40, "record_numbers": ["patients": many]])
        try require(f.model.recordNumberList.split(separator: "\n").count == 40, "every one of them, not only the four of the note")
        for size in f.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "forty marked folders: \(size)") }
    }),
    ("labelsNameTheirFolders", { f, require in
        let folders = (1...20).map { String(format: "%05d", $0) }
        let kept = KeptLabels(event: ["labels": [["attribute": "ROIName", "text": "Named", "files": 30, "patients": 25, "folders": folders],
                                                 ["attribute": "ROIName", "text": "Few", "files": 2, "patients": 2, "folders": ["00007", "00031"]]] as [[String: Any]], "complete": true])
        try require(kept.labels.map(\.folderText) == ["00001, 00002, 00003 and 22 more", "00007, 00031"], kept.labels.map(\.folderText).joined(separator: "|"))
        try require(kept.matching("00031").map(\.text) == ["Few"] && kept.matching("00020").map(\.text) == ["Named"] && kept.matching("0001, 00").isEmpty, "the search finds numbers")
        let rows = kept.table.split(separator: "\n")
        try require(rows[1].hasSuffix("\t25\t" + folders.joined(separator: ", ") + " and 5 more") && rows[2].hasSuffix("\t2\t00007, 00031"), kept.table)
    }),
    ("labelsInSeveralParts", { f, require in
        func part(_ number: Int, _ count: Int, _ texts: [String], complete: Bool = true) -> [String: Any] {
            ["event": "kept_labels", "part": number, "parts": count, "complete": complete,
             "labels": texts.map { ["attribute": "ROIName", "text": $0, "files": 1, "patients": 1] as [String: Any] }]
        }
        @MainActor func run(_ parts: [[String: Any]]) -> KeptLabels? {
            f.run([f.scanEvent()] + parts + [["event": "complete", "processed": 13, "patients": 3]])
            return f.model.keptLabels
        }
        f.check(f.scanEvent())
        let whole = run([part(1, 3, ["a", "b"]), part(2, 3, ["c"]), part(3, 3, ["d"])])
        try require(whole?.labels.map(\.text) == ["a", "b", "c", "d"] && Set(whole?.labels.map(\.id) ?? []).count == 4 && whole?.complete == true, "joined")
        try require(run([part(1, 2, ["a"], complete: false), part(2, 2, ["b"], complete: false)])?.complete == false, "the warning stays")
        for (name, parts) in [("the last is missing", [part(1, 2, ["a"])]), ("the first is missing", [part(2, 2, ["b"])]),
                              ("one is missing", [part(1, 3, ["a"]), part(3, 3, ["c"])]), ("other totals", [part(1, 2, ["a"]), part(2, 3, ["b"])]),
                              ("a repeat", [part(1, 3, ["a"]), part(2, 3, ["b"]), part(2, 3, ["b"])])] {
            try require(run(parts) == nil, "no list if \(name)")
        }
    }),
    ("aVeryLongLabelList", { f, require in
        var joined = KeptLabelParts(), list: KeptLabels?
        for part in 1...20 {
            list = joined.add(["part": part, "parts": 20, "complete": false, "labels": (0..<5000).map {
                ["attribute": "SeriesDescription", "text": "synthetic label \(part) \($0)", "files": 1, "patients": 1, "folders": ["00001"]] as [String: Any] }])
        }
        try require(list?.labels.count == 100_000 && list?.warning?.hasPrefix("Incomplete: only 100,000 labels") == true, "all of them, with the warning")
        let start = Date()
        try require(list?.matching("LABEL 20 4999").count == 1 && list?.matching("absent").isEmpty == true, "search")
        let seconds = Date().timeIntervalSince(start)
        print("two searches of 100,000 labels: \(seconds) s")
        try require(seconds < 2, "a search has to stay usable: \(seconds) s")
    }),
    ("severalDroppedItems", { f, require in
        let two = [NSItemProvider(object: f.source as NSURL), NSItemProvider(object: f.output as NSURL)]
        let words = "Drop one folder: the one that contains the patient folders."
        f.model.source = nil
        try require(!f.model.acceptDrop([]) && f.model.errorMessage == nil, "nothing dropped, nothing said")
        try require(!f.model.acceptDrop(two) && f.model.errorMessage == words && f.model.problem == .input, "an input problem without a batch")
        let g = try Fixture(); defer { g.cleanup() }
        g.check(g.scanEvent())
        try require(!g.model.acceptDrop(two) && g.model.selectionNote == words + " Nothing was changed." && g.model.errorMessage == nil && g.model.canAnonymize, "a note with one")
        g.model.beginRunState(isScan: false, output: g.output)
        try require(!g.model.acceptDrop(two) && g.model.selectionNote == nil, "ignored during a run")
    }),
    ("aDerivedLocationFollowsTheBatch", { f, require in
        let first = f.root.appendingPathComponent("study-a/batch", isDirectory: true), second = f.root.appendingPathComponent("study-b/batch", isDirectory: true)
        for folder in [first, second] { try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true) }
        @MainActor func choose(_ url: URL) { f.model.selectSource(url); f.model.finishRun(code: 0, cancelled: false, isScan: true, output: nil) }
        f.model.source = nil; f.model.outputParent = nil
        choose(first)
        try require(f.model.outputParent?.lastPathComponent == "study-a", "beside the first batch")
        choose(second)
        try require(f.model.outputParent?.lastPathComponent == "study-b", "and then beside the next one")
        f.model.beginRunState(isScan: false, output: f.output)
        f.model.receive(["event": "error", "message": "Synthetic.", "cleanup_failed": true])
        f.model.finishRun(code: 1, cancelled: false, isScan: false, output: f.output)
        f.model.selectSource(first)
        try require(f.model.cleanupIncomplete && f.model.outputParent?.lastPathComponent == "study-b", "stays while the warning shows it")
        f.model.dismissNotice()
        try require(f.model.errorMessage == nil && f.model.outputParent?.lastPathComponent == "study-a", "then follows again")
        f.model.setOutputParent(f.output); choose(second)
        try require(f.model.outputParent?.path == f.output.path, "a chosen location stays")
        let defaults = UserDefaults(suiteName: f.suite)!
        let later = BatchModel(defaults: defaults)      // restores the location chosen above
        later.selectSource(first); later.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        later.selectSource(second); later.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        try require(later.outputParent?.path == f.output.path, "a remembered location stays")
    }),
    ("theSummaryIsKeptAndSaved", { f, require in
        let text = "Pseudonymized DICOM batch: summary\nPatients: 3\n", event: [String: Any] = ["event": "summary", "text": text]
        let done: [String: Any] = ["event": "complete", "processed": 13, "patients": 3]
        f.check(f.scanEvent()); f.model.receive(event)
        try require(f.model.summaryText == nil, "not after a check")
        f.run([f.scanEvent(), event, ["event": "error", "message": "Synthetic problem."]], code: 1)
        try require(f.model.summaryText == nil, "not after a failed run")
        f.check(f.scanEvent()); f.run([f.scanEvent(), event, ["event": "kept_labels", "labels": [label], "complete": false], done])   // the widest row of buttons
        try require(f.model.summaryText == text, "kept for a completed one")
        let result = f.output.appendingPathComponent("Anonymized_synthetic", isDirectory: true)
        try FileManager.default.createDirectory(at: result.appendingPathComponent("00001"), withIntermediateDirectories: true)
        let link = f.root.appendingPathComponent("link")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: result)
        for place in [f.source, f.source.appendingPathComponent("00001"), result, result.appendingPathComponent("00001"), link] {
            f.model.refusingSummaryPlace = false
            let target = place.appendingPathComponent("batch-summary.txt")
            f.model.saveSummary(to: target)
            try require(f.model.refusingSummaryPlace && !FileManager.default.fileExists(atPath: target.path), "refused: " + place.path)
        }
        f.model.refusingSummaryPlace = false
        let target = f.output.appendingPathComponent("batch-summary.txt")
        f.model.saveSummary(to: target)
        try require(try String(contentsOf: target, encoding: .utf8) == text && !f.model.refusingSummaryPlace && f.model.selectionNote == nil, "saved beside the output")
        f.model.saveSummary(to: f.root.appendingPathComponent("missing/batch-summary.txt"))
        try require(f.model.selectionNote == "The file could not be saved. Choose another location." && f.model.errorMessage == nil && f.model.summary != nil, "no batch problem")
        for size in f.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "completed with a summary: \(size)") }
        f.model.beginRunState(isScan: true, output: nil)
        try require(f.model.summaryText == nil, "a new check drops it")
    }),
    ("timeLeftInAStep", { f, require in
        try require(remainingText(elapsed: 19, done: 500, start: 0, total: 1000) == nil && remainingText(elapsed: 100, done: 49, start: 0, total: 1000) == nil
                    && remainingText(elapsed: 100, done: 1000, start: 0, total: 1000) == nil && remainingText(elapsed: 100, done: 29, start: 10, total: 100) == nil, "too little to say")
        try require(remainingText(elapsed: 100, done: 900, start: 0, total: 1000) == "less than a minute left in this step", "short")
        try require(remainingText(elapsed: 100, done: 110, start: 10, total: 1010) == "about 15 min left in this step", remainingText(elapsed: 100, done: 110, start: 10, total: 1010) ?? "none")
        try require(remainingText(elapsed: 1000, done: 100, start: 0, total: 1000) == "about 2 h 30 min left in this step", "long")
        f.check(f.scanEvent())
        f.model.beginRunState(isScan: false, output: f.output); f.model.receive(f.scanEvent(["00010"]))
        f.model.receive(["event": "scan", "patients": [["id": "00001", "files": 1000, "series": 1]], "total_files": 1000])
        f.model.noteStep(at: Date().addingTimeInterval(-1000))     // so that the window, which asks with the real time, has the text
        f.model.receive(["event": "progress", "processed": 100, "total_files": 1000, "patient_id": String(repeating: "7", count: 64)])
        try require(f.model.remaining(at: Date()) == "about 2 h 31 min left in this step" || f.model.remaining(at: Date()) == "about 2 h 30 min left in this step", f.model.remaining(at: Date()) ?? "none")
        let long = "/Synthetic/" + String(repeating: "Long folder name ", count: 12)
        f.model.source = URL(fileURLWithPath: long); f.model.outputParent = URL(fileURLWithPath: long)
        let later = Date().addingTimeInterval(100)
        try require(f.model.remaining(at: later)?.hasSuffix("left in this step") == true, "writing")
        for size in f.sizes() { try require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "with the time left: \(size)") }
        f.model.receive(["event": "progress", "processed": 1000, "total_files": 1000])
        f.model.receive(["event": "audit_progress", "audited_files": 0, "total_files": 1000])
        f.model.receive(["event": "audit_progress", "audited_files": 30, "total_files": 1000])
        try require(f.model.remaining(at: later) == nil, "a new step starts over")
        f.model.receive(["event": "audit_progress", "audited_files": 600, "total_files": 1000])
        try require(f.model.remaining(at: later)?.hasSuffix("left in this step") == true, "checking")
        f.model.cancel()
        try require(f.model.remaining(at: later) == nil, "not while cancelling")
        try require(acceptedTypes.contains("RT Plan files and registrations (REG)"), "the types named on the first screen")
    }),
    ("cancelledCheck", { f, require in
        f.model.setLeaveOut(LeaveOut(unsupported: true, patients: ["00002"]))
        f.model.beginRunState(isScan: true, output: nil)
        f.model.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        try require(f.model.leftOutDetail == "files of unsupported types and 1 patient folder" && !f.model.canAnonymize, "the choices stay visible without counts")
    })
]

@main struct LeaveOutModelTests {
    @MainActor static func main() {
        let wanted = CommandLine.arguments.dropFirst()
        var failed = false
        for (name, scenario) in scenarios where wanted.isEmpty || wanted.contains(name) {
            do {
                let fixture = try Fixture()
                defer { fixture.cleanup() }
                try scenario(fixture) { if !$0 { throw LeaveOutCheckFailure(detail: $1) } }
                print("PASS " + name)
            } catch { failed = true; print("FAIL \(name): \(error)") }
        }
        if failed { exit(1) }
    }
}
