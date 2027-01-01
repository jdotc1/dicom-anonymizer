import SwiftUI
import LumenUI
import AppKit

// Runs that end without a result, warnings that stay, retries, cancelling, record numbers, the batch state and the words
// around them. Invented data, stand-in engines and invented events; no engine and no window.
// Set DICOM_SNAPSHOT_DIR to also write pictures of the new states.

private struct EndingFailure: Error { let detail: String }

@MainActor
private struct Fixture {
    let root: URL
    let suite = NSTemporaryDirectory() + "DICOMEndingChecks." + UUID().uuidString
    let defaults: UserDefaults
    let model: BatchModel
    var source: URL { root.appendingPathComponent("batch", isDirectory: true) }
    var output: URL { root.appendingPathComponent("output", isDirectory: true) }
    var records: URL { root.appendingPathComponent("records", isDirectory: true) }
    var result: URL { output.appendingPathComponent("Anonymized_synthetic", isDirectory: true) }

    init(delay: TimeInterval = 15) throws {
        let base = ProcessInfo.processInfo.environment["DICOM_TEST_ROOT"].map { URL(fileURLWithPath: $0) } ?? FileManager.default.temporaryDirectory
        root = base.appendingPathComponent(UUID().uuidString, isDirectory: true)
        guard let store = UserDefaults(suiteName: suite) else { throw EndingFailure(detail: "preferences") }
        defaults = store
        model = BatchModel(defaults: store, forceStopDelay: delay)
        for url in [source.appendingPathComponent("00001"), source.appendingPathComponent("00002"), output, records] {
            try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        }
        model.source = source; model.outputParent = output
    }
    nonisolated func cleanup() {
        UserDefaults().removePersistentDomain(forName: suite)
        try? FileManager.default.removeItem(at: root)
    }
    var scanEvent: [String: Any] {
        ["event": "scan", "patients": [["id": "00001", "files": 2, "series": 1], ["id": "00002", "files": 3, "series": 1]] as [[String: Any]],
         "total_files": 5, "excluded_files": 0]
    }
    func scanned(_ extra: [String: Any] = [:]) {
        model.beginRunState(isScan: true, output: nil)
        model.receive(scanEvent.merging(extra) { _, new in new })
        model.finishRun(code: 0, cancelled: false, isScan: true, output: nil)
    }
    /// A record as the engine writes it, with the staging folder it names if the phase has one.
    func record(_ phase: String, pid: Int = 0) throws -> (journal: URL, staging: URL) {
        let journal = records.appendingPathComponent(UUID().uuidString + ".json")
        let staging = output.appendingPathComponent(".dicom-batch-fixture", isDirectory: true)
        var entry: [String: Any] = ["schema": 1, "operation_id": UUID().uuidString, "pid": pid, "phase": phase, "output": result.path]
        if phase != "started" && phase != "cleaned" {
            try FileManager.default.createDirectory(at: staging, withIntermediateDirectories: true)
            guard let identity = InterruptionRecovery.identity(staging) else { throw EndingFailure(detail: "identity") }
            entry["staging"] = staging.path; entry["device"] = identity.0; entry["inode"] = identity.1
        }
        try JSONSerialization.data(withJSONObject: entry).write(to: journal)
        return (journal, staging)
    }
    /// A stand-in engine that writes the record and staging folder itself, then does what `after` says.
    func worker(_ after: String, phase: String?) -> EngineRunner {
        let staging = output.appendingPathComponent(".dicom-batch-fixture", isDirectory: true), result = result
        var write = ""
        if let phase {
            write = "mkdir -p \"$2\"; set -- \"$1\" \"$2\" $(stat -f '%d %i' \"$2\"); printf '{\"schema\":1,\"operation_id\":\"\(UUID().uuidString)\",\"pid\":0,\"phase\":\"\(phase)\",\"output\":\"\(result.path)\",\"staging\":\"%s\",\"device\":%s,\"inode\":%s}' \"$2\" \"$3\" \"$4\" > \"$1\"; "
        }
        let script = write + after
        return EngineRunner(command: { args in
            guard let index = args.firstIndex(of: "--journal") else { return nil }
            return (URL(fileURLWithPath: "/bin/sh"), ["-c", script, "fixture", args[index + 1], staging.path])
        })
    }
    func launch(_ worker: EngineRunner) {
        model.launch(arguments: [], isScan: false, output: result, worker: worker, journalDirectory: records)
    }
    func wait(_ what: String, _ done: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(8)
        while !done() {
            if Date() > deadline { throw EndingFailure(detail: "timeout: " + what) }
            try await Task.sleep(for: .milliseconds(10))
        }
    }
    /// What the window's content takes up in the smallest window, in light and dark; with a picture of each.
    func fits(_ name: String, _ other: BatchModel? = nil) throws {
        let model = other ?? self.model
        for scheme in [ColorScheme.light, .dark] {
            let view = BatchView(model: model).content.lumenPaletteRoot(windowChrome: false).environment(\.colorScheme, scheme)
            let size = NSHostingController(rootView: view).sizeThatFits(in: BatchView.smallest)
            if size.width > BatchView.smallest.width || size.height > BatchView.smallest.height { throw EndingFailure(detail: "\(name) does not fit: \(size)") }
            guard let directory = ProcessInfo.processInfo.environment["DICOM_SNAPSHOT_DIR"] else { continue }
            let framed = view.frame(width: BatchView.smallest.width, height: BatchView.smallest.height, alignment: .top).background(Color(nsColor: .windowBackgroundColor))
            let host = NSHostingView(rootView: framed)
            host.appearance = NSAppearance(named: scheme == .dark ? .darkAqua : .aqua)
            host.frame = NSRect(x: 0, y: 0, width: BatchView.smallest.width, height: BatchView.smallest.height)
            // Never ordered front: it only gives the controls a window to draw in.
            let window = NSWindow(contentRect: host.frame, styleMask: [.borderless], backing: .buffered, defer: true)
            window.appearance = host.appearance; window.contentView = host
            host.layoutSubtreeIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.2))
            guard let image = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { continue }
            host.cacheDisplay(in: host.bounds, to: image)
            try image.representation(using: .png, properties: [:])?
                .write(to: URL(fileURLWithPath: directory).appendingPathComponent("\(name)-\(scheme == .dark ? "dark" : "light").png"))
        }
    }
}

private let staging = ".dicom-batch-fixture"
private let progress = "printf '{\"event\":\"progress\",\"processed\":1,\"total_files\":5}\\n'; "

@MainActor
private func check(_ name: String) async throws {
    func require(_ condition: Bool, _ message: @autoclosure () -> String) throws { if !condition { throw EndingFailure(detail: message()) } }
    let f = try Fixture(delay: 0.3); defer { f.cleanup() }
    let model = f.model
    var said: String { model.errorMessage ?? "no message" }

    switch name {
    case "killedRunNamesTheHiddenFolder":
        var quit: Bool?
        f.launch(f.worker(progress + "kill -KILL $$", phase: "allocated"))
        try await f.wait("end") { !model.busy }
        try require(model.cleanupIncomplete && said.contains(staging) && !said.contains("Anonymized_"), said)
        try require(model.problemURL?.lastPathComponent == staging && model.canShowProblemFolder && model.canDismissNotice, "location and buttons")
        try require(model.summary == nil && !model.canAnonymize && !model.canScan, "no readiness")
        try f.fits("killed-leftover")
        model.beginRunState(isScan: false, output: f.result); model.prepareToQuit { quit = $0 }
        let again = try f.record("allocated")
        model.finishRun(code: 9, cancelled: false, isScan: false, output: f.result)
        _ = again
        try require(quit == false, "quitting is refused while the outcome is open")
    case "endingsByRecord":
        for (phase, words, clean) in [("cleaned", "incomplete output was removed", true), ("started", "before it wrote any files", true)] {
            let g = try Fixture(); defer { g.cleanup() }
            g.launch(g.worker("printf '{\"schema\":1,\"operation_id\":\"\(UUID().uuidString)\",\"pid\":0,\"phase\":\"\(phase)\",\"output\":\"\(g.result.path)\"}' > \"$1\"; kill -KILL $$", phase: nil))
            try await g.wait("end") { !g.model.busy }
            try require(g.model.errorMessage?.contains(words) == true && clean && g.model.problemURL == nil && g.model.canScan, g.model.errorMessage ?? "none")
            try require((try? FileManager.default.contentsOfDirectory(atPath: g.records.path))?.isEmpty == true, "a settled record is retired")
        }
        f.launch(f.worker("kill -KILL $$", phase: nil))
        try await f.wait("end") { !model.busy }
        try require(said.contains("before it wrote any files"), said)
        let g = try Fixture(); defer { g.cleanup() }
        g.launch(g.worker(progress + "kill -KILL $$", phase: nil))
        try await g.wait("end") { !g.model.busy }
        try require(g.model.errorMessage?.contains("may already be present") == true && g.model.problemURL?.path == g.output.path, "no record after writing: \(g.model.errorMessage ?? "")")
    case "publishedWithoutConfirmation":
        let entry = try f.record("publishing")
        try FileManager.default.moveItem(at: entry.staging, to: f.result)
        model.beginRunState(isScan: false, output: f.result)
        let (leftover, _) = InterruptionRecovery.leftover(entry.journal, output: f.result, wroteNothing: false)
        guard case .output(let folder) = leftover else { throw EndingFailure(detail: "the output of the record") }
        try require(folder.path == f.result.path, folder.path)
    case "warningStaysThroughChanges":
        f.launch(f.worker(progress + "kill -KILL $$", phase: "allocated"))
        try await f.wait("end") { !model.busy }
        let warning = said, location = model.problemURL
        model.setCleanJSONSidecars(true)
        try require(model.errorMessage == warning && model.problemURL == location && !model.busy, "checkbox")
        let other = f.root.appendingPathComponent("other", isDirectory: true)
        try FileManager.default.createDirectory(at: other, withIntermediateDirectories: true)
        model.selectSource(other)
        try require(model.source?.path == other.path && model.errorMessage == warning && model.problemURL == location && model.patientRows.isEmpty, "folder")
        model.setOutputParent(other)
        try require(model.errorMessage == warning && model.cleanupIncomplete, "output location")
        _ = model.acceptDrop([]); model.selectSource(f.root.appendingPathComponent("report.json"))
        try require(model.errorMessage == warning && model.selectionNote != nil, "a file")
    case "dismissRemovesOnlyTheRecord":
        let entry = try f.record("allocated")
        model.source = nil
        _ = model.receiveInterruptionScan(InterruptionRecovery.scan(in: f.records))
        try require(model.canDismissNotice, said)
        try require(model.problemTitle == "Incomplete output needs attention", model.problemTitle)
        model.requestDismissNotice()
        try require(model.confirmingDismiss && model.dismissQuestion.contains("still exists") && model.dismissQuestion.contains(entry.staging.path), model.dismissQuestion)
        try f.fits("notice-dismiss")
        model.dismissNotice()
        try require(model.errorMessage == nil && !FileManager.default.fileExists(atPath: entry.journal.path), "dismissed")
        try require(FileManager.default.fileExists(atPath: entry.staging.path), "the folder stays")
    case "dismissKeepsALiveRecord":
        let entry = try f.record("allocated")
        model.source = nil
        _ = model.receiveInterruptionScan(InterruptionRecovery.scan(in: f.records))
        // The same record, now owned by a running process (this one).
        var owned = try JSONSerialization.jsonObject(with: Data(contentsOf: entry.journal)) as? [String: Any] ?? [:]
        owned["pid"] = Int(getpid())
        try JSONSerialization.data(withJSONObject: owned).write(to: entry.journal)
        model.dismissNotice()
        try require(model.errorMessage != nil && model.selectionNote != nil && FileManager.default.fileExists(atPath: entry.journal.path), "kept")
    case "dismissKeepsAChangedRecord":
        let entry = try f.record("allocated")
        model.source = nil
        _ = model.receiveInterruptionScan(InterruptionRecovery.scan(in: f.records))
        var changed = try Data(contentsOf: entry.journal); changed.append(10)
        try changed.write(to: entry.journal)
        model.dismissNotice()
        try require(model.errorMessage != nil && model.selectionNote != nil && FileManager.default.fileExists(atPath: entry.journal.path), "a changed record is kept")
    case "outputErrorsCanBeTriedAgain":
        for issue in ["space", "permissions", "unavailable", "conflict", "unknown"] {
            f.scanned()
            model.beginRunState(isScan: false, output: f.result); model.receive(f.scanEvent)
            model.receive(["event": "error", "message": "Synthetic output problem.", "output_issue": issue])
            model.finishRun(code: 1, cancelled: false, isScan: false, output: f.result)
            try require(model.canRetryOutput && model.recoveryMessage.contains("try again") || issue == "conflict", issue + ": " + model.recoveryMessage)
            try f.fits("output-" + issue)
            model.retryOutput()
            try require(model.busy && model.scanning && model.errorMessage == nil, issue + " checks again")
            model.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        }
        f.scanned()
        model.beginRunState(isScan: false, output: f.result); model.receive(f.scanEvent)
        model.receive(["event": "error", "message": "Synthetic conflict.", "output_issue": "conflict"])
        model.finishRun(code: 1, cancelled: false, isScan: false, output: f.result)
        model.setOutputParent(f.output)
        try require(model.errorMessage == nil && model.canAnonymize, "choosing a location after a conflict")
    case "cancelAsksDuringARun":
        model.beginRunState(isScan: false, output: f.result)
        model.requestCancel()
        try require(model.confirmingCancel && !model.cancelling, "asks")
        model.finishRun(code: 0, cancelled: false, isScan: false, output: f.result)
        try require(!model.confirmingCancel, "the question ends with the run")
        model.cancel()
        try require(!model.cancelling, "nothing left to cancel")
        model.beginRunState(isScan: true, output: nil)
        model.requestCancel()
        try require(!model.confirmingCancel && model.cancelling, "a check stops at once")
    case "rememberedLocationIsKept":
        let away = f.root.appendingPathComponent("away", isDirectory: true)
        f.defaults.set(away.path, forKey: BatchModel.outputDefaultsKey)
        let later = BatchModel(defaults: f.defaults)
        try require(later.outputParent == nil && later.unavailableOutput == away.path, "kept, not used")
        try require(f.defaults.string(forKey: BatchModel.outputDefaultsKey) == away.path, "still stored")
        later.selectSource(f.source)
        try require(later.outputParent == nil, "no folder beside the batch in its place")
        later.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        try FileManager.default.createDirectory(at: away, withIntermediateDirectories: true)
        later.recheckSavedOutput()
        try require(later.outputParent?.path == away.path && later.unavailableOutput == nil, "back when the app becomes active")
        try FileManager.default.removeItem(at: away)
        let third = BatchModel(defaults: f.defaults)
        try FileManager.default.createDirectory(at: away, withIntermediateDirectories: true)
        third.source = f.source; third.scan()
        try require(third.outputParent?.path == away.path, "back at the next check")
        f.defaults.set(f.root.appendingPathComponent("gone/" + String(repeating: "Long folder name ", count: 12)).path, forKey: BatchModel.outputDefaultsKey)
        let shown = try Fixture(); defer { shown.cleanup() }
        shown.defaults.set("/Synthetic/" + String(repeating: "Long folder name ", count: 12), forKey: BatchModel.outputDefaultsKey)
        let model = BatchModel(defaults: shown.defaults)
        model.selectSource(shown.source)
        model.receive(shown.scanEvent); model.finishRun(code: 0, cancelled: false, isScan: true, output: nil)
        try require(model.ready && !model.canAnonymize, "a location has to be chosen")
        try shown.fits("location-unavailable", model)
    case "aFileKeepsTheBatch":
        f.scanned()
        model.selectSource(f.root.appendingPathComponent("anonymization-report.json"))
        try require(model.source == f.source && model.ready && model.patientRows.count == 2 && model.errorMessage == nil && model.selectionNote != nil, "batch stays")
        try f.fits("not-a-folder-ready")
        model.beginRunState(isScan: false, output: f.result); model.receive(f.scanEvent)
        model.receive(["event": "kept_labels", "labels": [["attribute": "ROIName", "text": "synthetic", "files": 1, "patients": 1] as [String: Any]], "complete": true])
        model.receive(["event": "complete", "processed": 5, "patients": 2])
        model.finishRun(code: 0, cancelled: false, isScan: false, output: f.result)
        let summary = model.summary
        model.selectSource(f.root.appendingPathComponent("anonymization-report.json"))
        model.setCleanJSONSidecars(true)
        try require(!model.busy && model.summary == summary && model.keptLabels?.labels.count == 1 && model.cleanJSONSidecars, "summary and labels stay")
        try f.fits("not-a-folder-completed")
    case "forceStopIsOfferedAndUsed":
        f.launch(f.worker("trap '' TERM; " + progress + "while :; do sleep 0.02; done", phase: "allocated"))
        try await f.wait("progress") { model.processed > 0 }
        model.cancel()
        try require(!model.canForceStop, "not at once")
        try await f.wait("offer") { model.canForceStop }
        try require(model.busy && model.forceStopExplanation.contains("incomplete hidden folder"), "never by itself")
        try f.fits("force-stop")
        model.forceStop()
        try await f.wait("end") { !model.busy }
        try require(model.cleanupIncomplete && said.contains(staging) && !model.canForceStop, said)
    case "noForceStopAfterAnAnswer":
        f.launch(f.worker(progress + "exec sleep 30", phase: nil))
        try await f.wait("progress") { model.processed > 0 }
        model.cancel()
        try await f.wait("end") { !model.busy }
        try await Task.sleep(for: .milliseconds(500))
        try require(!model.canForceStop, "the run is over")
    case "countsAreWorded":
        model.beginRunState(isScan: true, output: nil)
        model.receive(["event": "scan_progress", "files_examined": 1, "folders_examined": 1])
        try require(model.progressDetail == "1 file · 1 folder examined", model.progressDetail)
    case "recordNumbersAreConfirmed":
        f.scanned(["record_numbers": ["patients": ["00002", "00001"]]])
        let note = "2 patient folders are named with a number that their files record, such as the patient ID: 00001 and 00002. These numbers will be in the output."
        try require(recordNumberNote(model.includedRecordNumbers) == note, recordNumberNote(model.includedRecordNumbers) ?? "none")
        model.anonymize()
        try require(model.confirmingRecordNumbers && !model.busy, "asks before the run")
        try require(!model.runArguments(source: f.source, output: f.result, acceptRecordNumbers: false).contains { $0.hasPrefix("--accept") }, "no flag unasked")
        try require(model.runArguments(source: f.source, output: f.result, acceptRecordNumbers: true).filter { $0.hasPrefix("--accept") }
                    == ["--accept-record-number=00001", "--accept-record-number=00002"], "one flag for each folder")
        model.confirmRecordNumbers()
        try require(model.busy && !model.confirmingRecordNumbers, "runs after yes")
        model.finishRun(code: 130, cancelled: true, isScan: false, output: f.result)
        model.ready = true; model.anonymize()
        try require(model.confirmingRecordNumbers && !model.busy, "the answer held for one run")
        model.confirmingRecordNumbers = false
        model.setIncluded("00001", false); model.setIncluded("00002", false); model.setIncluded("00001", true)
        try require(model.includedRecordNumbers == ["00001"], "folders left out do not count")
        try require(model.runArguments(source: f.source, output: f.result, acceptRecordNumbers: true).filter { $0.hasPrefix("--accept") }
                    == ["--accept-record-number=00001"], "no flag for a folder that is left out")
        model.beginRunState(isScan: false, output: f.result)
        model.receive(["event": "scan", "patients": [["id": "00001", "files": 2]], "total_files": 2, "record_numbers": ["patients": ["00001"]]])
        model.finishRun(code: 130, cancelled: true, isScan: false, output: f.result)
        model.setIncluded("00002", true)
        try require(model.includedRecordNumbers == ["00001", "00002"], "a folder left out of a run is still named when it returns")
        model.setIncluded("00001", false); model.setIncluded("00002", true)
        f.scanned(["record_numbers": ["patients": [String(repeating: "7", count: 64), "00002", "00003", "00004", "00005", "00006"]]])
        f.scanned(["record_numbers": ["patients": [String(repeating: "7", count: 16), "8811223"]], "patients": [
            ["id": String(repeating: "7", count: 16), "files": 2], ["id": "8811223", "files": 3]] as [[String: Any]],
                   "diffusion_values_removed": 4, "mosaics_without_count": 3, "excluded_files": 3,
                   "left_out": ["files": 2, "raw_data": 2, "sidecars": 1]])
        try f.fits("record-numbers-and-notes")
        f.scanned(["record_numbers": ["patients": [String(repeating: "7", count: 64), "00002", "00003", "00004", "00005", "00006"]], "patients": [
            ["id": String(repeating: "7", count: 64), "files": 2], ["id": "00002", "files": 3], ["id": "00003", "files": 3], ["id": "00004", "files": 3],
            ["id": "00005", "files": 3], ["id": "00006", "files": 3]] as [[String: Any]], "excluded_files": 3, "left_out": ["files": 2, "raw_data": 2, "sidecars": 1]])
        try f.fits("record-numbers-only")
    case "batchStateIsPassedBack":
        func expected() -> [String] {
            model.runArguments(source: f.source, output: f.result, acceptRecordNumbers: false).filter { $0.hasPrefix("--expect") }
        }
        f.scanned(["patients": [["id": "00001", "files": 2, "state": "0a1b"], ["id": "00002", "files": 3, "state": "2c3d"]] as [[String: Any]]])
        try require(expected() == ["--expect-folder=00001=0a1b", "--expect-folder=00002=2c3d"], "passed for each folder")
        model.setIncluded("00002", false)
        try require(expected() == ["--expect-folder=00001=0a1b"], "a folder that is left out is not expected")
        model.setIncluded("00002", true)
        f.scanned()
        try require(expected().isEmpty, "none sent, none passed")
        model.beginRunState(isScan: false, output: f.result)
        model.receive(["event": "error", "message": "The files changed. Check the batch again.", "batch_changed": true])
        model.finishRun(code: 1, cancelled: false, isScan: false, output: f.result)
        try require(model.canScan && model.recoveryTitle == "Check Again" && !model.canAnonymize, "check again")
    case "mosaicsAreShown":
        f.scanned(["mosaics_without_count": 3])
        let note = "3 mosaic images lack the number of slices they are made of: the scanner stored it only as private data that is removed. Converters cannot split them."
        try require(model.lostMosaicNote == note, model.lostMosaicNote ?? "none")
        model.beginRunState(isScan: false, output: f.result); model.receive(f.scanEvent)
        model.receive(["event": "complete", "processed": 5, "patients": 2, "mosaics_without_count": 3, "diffusion_values_removed": 4, "masked_labels": 2,
                       "rtstruct_image_references": ["not_in_output": 14], "left_out": ["patient_folders": 1, "files": 9, "annotated": 3, "raw_data": 2,
                       "unsupported_types": ["PT": 3], "sidecars": 1]])
        model.finishRun(code: 0, cancelled: false, isScan: false, output: f.result)
        try require(model.summary?.notes.count == 5 && model.summary?.notes.last == note, model.summary?.notes.joined(separator: "|") ?? "none")
        try f.fits("completed-all-notes")
        model.selectSource(f.root.appendingPathComponent("anonymization-report.json"))
        try f.fits("completed-all-notes-and-rejection")
    case "oneWarningFits":
        for field in ["mosaics_without_count", "diffusion_values_removed"] {
            f.scanned([field: 30000, "excluded_files": 30000, "left_out": ["files": 3, "raw_data": 2, "sidecars": 1]])
            try f.fits("one-warning-" + field)
        }
    case "publishedOutputIsTheLocation":
        f.launch(f.worker("mkdir -p \"$(dirname \"$2\")/Anonymized_synthetic\"; printf '{\"event\":\"complete\"}\\n'; exit 7", phase: nil))
        try await f.wait("end") { !model.busy }
        try require(model.summary == nil && model.problemURL?.path == f.result.path && model.canShowProblemFolder, said)
    case "aRefusedProjectKey":
        // A stand-in engine that stops only at the key, which the check never gets.
        let journals = f.records
        func engine() -> EngineRunner {
            EngineRunner(command: { args in
                let refused = args.contains("--project-key")
                return (URL(fileURLWithPath: "/bin/sh"), ["-c", refused ? "printf '{\"event\":\"error\",\"message\":\"Synthetic: the key is refused.\"}\\n'; exit 1"
                                                                        : "printf '{\"event\":\"scan\",\"total_files\":5}\\n'"])
            })
        }
        func go(isScan: Bool) async throws {
            let output = isScan ? nil : f.result
            model.launch(arguments: model.engineArguments(source: f.source, output: output), isScan: isScan, output: output, worker: engine(), journalDirectory: journals)
            try await f.wait("end") { !model.busy }
        }
        model.useProjectKey(f.root.appendingPathComponent("key.txt"))
        try await go(isScan: true)
        try require(model.canAnonymize, "the check has no key: " + said)
        try await go(isScan: false)
        try require(said == "Synthetic: the key is refused." && model.canScan && model.recoveryTitle == "Check Again" && !model.canAnonymize, said)
        try f.fits("refused-project-key")
        model.removeProjectKey()
        try require(model.projectKey == nil && model.errorMessage != nil, "it can be removed, or another chosen, while the message is shown")
        try await go(isScan: true)
        try require(model.canAnonymize, said)
    case "picturesOfTheOptions":
        model.source = nil; model.setKeepIntervals(true); model.source = f.source
        try f.fits("options-on")
        let intervals = ["folders_moved": 6, "folders_not_moved": 3, "values_not_kept": 12]
        let notes: [String: Any] = ["time_intervals": intervals, "time_steps_removed": 120, "diffusion_values_removed": 4, "mosaics_without_count": 3]
        f.scanned(notes.merging(["record_numbers": ["patients": ["00001"]], "excluded_files": 3]) { _, new in new })
        try f.fits("options-every-warning")
        model.useProjectKey(f.root.appendingPathComponent("DICOM Anonymizer project key.txt"))
        model.beginRunState(isScan: false, output: f.result); model.receive(f.scanEvent)
        model.receive(notes.merging(["event": "complete", "processed": 5, "patients": 2, "masked_labels": 2, "project_key": true,
                                     "rtstruct_image_references": ["not_in_output": 14]]) { _, new in new })
        model.finishRun(code: 0, cancelled: false, isScan: false, output: f.result)
        try f.fits("options-completed")
        model.summary = nil; model.removeProjectKey(); model.setKeepIntervals(false)
        model.finishRun(code: 130, cancelled: true, isScan: true, output: nil)
        f.scanned()
        try require(!model.busy && !model.keepIntervals && model.projectKey == nil, "both options off")
        try f.fits("options-off")
    case "quitSaysWhatCancelSays":
        model.beginRunState(isScan: false, output: f.result)
        try require(AppDelegate().quitAlert(model).informativeText.hasPrefix("If you stop now, nothing is published."), "while writing")
        model.receive(f.scanEvent)
        model.receive(["event": "progress", "processed": 5, "total_files": 5])
        model.receive(["event": "audit_progress", "audited_files": 5, "total_files": 5])
        model.receive(["event": "phase", "name": "finalizing"])
        try require(AppDelegate().quitAlert(model).informativeText == model.cancelQuestion && model.cancelQuestion.contains("may still be published"), model.cancelQuestion)
    case "aCheckCutInTheMiddleOfALine":
        for isScan in [true, false] {
            let output = isScan ? nil : f.result
            model.launch(arguments: isScan ? ["--scan"] : [], isScan: isScan, output: output,
                         worker: EngineRunner(command: { _ in (URL(fileURLWithPath: "/bin/sh"), ["-c", "printf '{\"event\":\"scan_prog'; exit 1"]) }), journalDirectory: nil)
            try await f.wait("end") { !model.busy }
            let details = model.errorDetails(version: "0", build: "0") ?? ""
            if isScan {
                try require(said == "The engine's answer could not be read. Check the batch again." && !details.contains("publication uncertain") && !model.canShowProblemFolder, details)
            } else {
                try require(said.contains("completed output may already be present") && details.contains("Output publication uncertain"), details)
            }
        }
        var events: [[String: Any]] = []
        let delivery = EngineEventDelivery(checking: true)
        delivery.deliver([Data("{\"event\":\"complete\"}".utf8)]) { _ in }
        delivery.finish(code: 1, cancelled: false, event: { events.append($0) }, finished: { _, _ in })
        try require(events.count == 1 && events[0]["output_published"] == nil, "conflicting endings of a check name no output")
    case "aStagingFolderThatCannotBeFound":
        let words = "Synthetic: the staging folder could not be found."
        model.beginRunState(isScan: false, output: f.result)
        model.receive(["event": "error", "message": words, "cancelled": false, "cleanup_failed": true])
        model.finishRun(code: 1, cancelled: false, isScan: false, output: f.result)
        try require(said == words && model.problemTitle == "Incomplete output needs attention" && model.recoveryMessage.contains("incomplete staging")
                    && model.problemURL == nil && !model.canScan, said)
        try f.fits("staging-not-found")
    case "aNoticeHasItsOwnHeading":
        let entry = try f.record("publishing")
        try FileManager.default.moveItem(at: entry.staging, to: f.result)
        model.source = nil
        _ = model.receiveInterruptionScan(InterruptionRecovery.scan(in: f.records))
        try require(model.problemTitle == "Previous batch needs review" && model.status == "Previous batch needs review." && said.hasPrefix("Confirmed: the output folder"),
                    model.problemTitle + " | " + model.status)
        try f.fits("notice-heading")
    case "newWordsAndKinds":
        try require(LeftOut(rawData: 2).detail == "2 files without an image, such as raw data", LeftOut(rawData: 2).detail ?? "none")
        try require(LeftOut(annotated: 2, rawData: 1).detail == "2 annotated images or screen captures and 1 file without an image", LeftOut(annotated: 2, rawData: 1).detail ?? "none")
        try require(LeaveOutOffer(annotated: 3).choices.map(\.title) == ["Leave out images with burned-in text or overlays, and screen captures (3 files)"], "choice")
        model.beginRunState(isScan: true, output: nil)
        model.receive(["event": "error", "message": "Synthetic.", "problems": [["kind": "screen_capture", "place": "00001/a", "files": 1, "patient": "00001"],
                      ["kind": "something_new", "place": "00001/b", "files": 1, "patient": "00001"], ["place": "00001/c", "files": 1, "patient": "00001"]] as [[String: Any]]])
        model.finishRun(code: 1, cancelled: false, isScan: true, output: nil)
        let details = model.errorDetails(version: "0", build: "0") ?? ""
        try require(details.contains("00001/a: screen capture") && details.contains("00001/b: something new") && details.hasSuffix("• 00001/c"), details)
    default: throw EndingFailure(detail: "unknown check")
    }
}

@main struct EngineEndingTests {
    @MainActor static func main() async {
        _ = NSApplication.shared
        let names = ["killedRunNamesTheHiddenFolder", "endingsByRecord", "publishedWithoutConfirmation", "warningStaysThroughChanges",
                     "dismissRemovesOnlyTheRecord", "dismissKeepsAChangedRecord", "dismissKeepsALiveRecord", "oneWarningFits", "publishedOutputIsTheLocation", "outputErrorsCanBeTriedAgain", "cancelAsksDuringARun",
                     "rememberedLocationIsKept", "aFileKeepsTheBatch", "forceStopIsOfferedAndUsed", "noForceStopAfterAnAnswer", "countsAreWorded",
                     "recordNumbersAreConfirmed", "batchStateIsPassedBack", "mosaicsAreShown", "newWordsAndKinds", "aRefusedProjectKey", "picturesOfTheOptions",
                     "quitSaysWhatCancelSays", "aCheckCutInTheMiddleOfALine", "aStagingFolderThatCannotBeFound", "aNoticeHasItsOwnHeading"]
        var failed = false
        for name in CommandLine.arguments.count > 1 ? Array(CommandLine.arguments.dropFirst()) : names {
            do { try await check(name); print("PASS " + name) } catch { failed = true; print("FAIL \(name): \(error)") }
        }
        if failed { exit(1) }
    }
}
