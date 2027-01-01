import SwiftUI
import AppKit
import UniformTypeIdentifiers
import Security
import LumenTokens
import LumenUI

struct PatientRow: Identifiable, Equatable {
    let id: String
    let files: Int
    let series: Int
    var state: String? = nil        // stands for the files that the check read

    static func list(_ value: Any?) -> [PatientRow] {
        (value as? [Any] ?? []).compactMap { item in
            guard let row = item as? [String: Any], let id = row["id"] as? String, !id.isEmpty else { return nil }
            return PatientRow(id: id, files: eventCount(row["files"]) ?? 0, series: eventCount(row["series"]) ?? 0,
                              state: (row["state"] as? String).flatMap { $0.isEmpty || !$0.allSatisfy(\.isHexDigit) ? nil : $0 })
        }
    }
}

func counted(_ count: Int, _ noun: String, _ nouns: String? = nil) -> String {
    "\(count.formatted()) \(count == 1 ? noun : nouns ?? noun + "s")"
}

func joinedList(_ items: [String]) -> String {
    items.count < 2 ? items.joined() : items.dropLast().joined(separator: ", ") + " and " + items[items.count - 1]
}

/// What the user chose to leave out of the batch.
struct LeaveOut: Equatable {
    var unsupported = false
    var annotated = false
    var patients: Set<String> = []
    var arguments: [String] {
        (unsupported ? ["--leave-out", "unsupported"] : []) + (annotated ? ["--leave-out", "annotated"] : [])
            + patients.sorted().flatMap { ["--leave-out-patient", $0] }
    }
    /// The choices in words, for when the last check gives no counts.
    var detail: String? {
        let parts = (unsupported ? ["files of unsupported types"] : []) + (annotated ? ["annotated images or screen captures"] : [])
            + (patients.isEmpty ? [] : [counted(patients.count, "patient folder")])
        return parts.isEmpty ? nil : joinedList(parts)
    }
}

extension LeaveOut {
    /// What one checkbox stands for.
    enum Part: Equatable {
        case unsupported, annotated, folders([String])
    }
    func contains(_ part: Part) -> Bool {
        switch part {
        case .unsupported: unsupported
        case .annotated: annotated
        case .folders(let folders): patients.isSuperset(of: folders)
        }
    }
    func setting(_ part: Part, _ chosen: Bool) -> LeaveOut {
        var result = self
        switch part {
        case .unsupported: result.unsupported = chosen
        case .annotated: result.annotated = chosen
        case .folders(let folders): if chosen { result.patients.formUnion(folders) } else { result.patients.subtract(folders) }
        }
        return result
    }
}

/// What can be left out so that the rest of a stopped batch can go on (`can_leave_out`).
struct LeaveOutOffer: Equatable {
    var unsupported = 0
    var annotated = 0
    var patients: [String] = []
    var patientsLeft = 0
}

extension LeaveOutOffer {
    init?(event value: Any?) {
        guard let fields = value as? [String: Any] else { return nil }
        self.init(unsupported: eventCount(fields["unsupported"]) ?? 0, annotated: eventCount(fields["annotated"]) ?? 0,
                  patients: (fields["patients"] as? [Any] ?? []).compactMap { $0 as? String }, patientsLeft: eventCount(fields["patients_left"]) ?? 0)
        if patientsLeft == 0 { patients = [] }
        if choices.isEmpty { return nil }
    }

    struct Choice: Identifiable, Equatable {
        let part: LeaveOut.Part
        let title: String
        var id: String { title }
    }
    var choices: [Choice] {
        var choices: [Choice] = []
        if unsupported > 0 {
            choices.append(Choice(part: .unsupported, title: "Leave out \(counted(unsupported, "file of an unsupported type", "files of unsupported types"))"))
        }
        if annotated > 0 {
            choices.append(Choice(part: .annotated, title: "Leave out images with burned-in text or overlays, and screen captures (\(counted(annotated, "file")))"))
        }
        if !patients.isEmpty {
            let named = joinedList(patients.count > 4 ? patients.prefix(4) + ["\(patients.count - 4) more"] : patients)
            choices.append(Choice(part: .folders(patients), title: "Leave out \(counted(patients.count, "patient folder")) with \(choices.isEmpty ? "" : "other ")problems; "
                                  + "\(patientsLeft.formatted()) \(patientsLeft == 1 ? "remains" : "remain"). Folders: \(named)."))
        }
        return choices
    }
}

/// What a check or run did leave out (`left_out`).
struct LeftOut: Equatable {
    var folders: [PatientRow] = []
    var folderCount = 0
    var unsupported = 0
    var annotated = 0
    var rawData = 0         // files without an image, such as raw data: always left out, never a choice
    var sidecars = 0
    var detail: String? { detail(choice: LeaveOut(), withRawData: true) }
    var rawDataDetail: String? { rawData > 0 ? counted(rawData, "file without an image, such as raw data", "files without an image, such as raw data") : nil }
    /// A choice that is in force is named even if it has no effect at the moment.
    func detail(choice: LeaveOut, withRawData: Bool = false) -> String? {
        var parts: [String] = []
        if folderCount > 0 { parts.append(counted(folderCount, "patient folder")) }
        if unsupported > 0 { parts.append(counted(unsupported, "file of an unsupported type", "files of unsupported types")) }
        else if choice.unsupported { parts.append("files of unsupported types") }
        if annotated > 0 { parts.append(counted(annotated, "annotated image or screen capture", "annotated images or screen captures")) }
        else if choice.annotated { parts.append("annotated images or screen captures") }
        // The short form in a list, so that its commas cannot be read as further items.
        if withRawData, rawData > 0 {
            parts.append(parts.isEmpty && sidecars == 0 ? rawDataDetail ?? "" : counted(rawData, "file without an image", "files without an image"))
        }
        if sidecars > 0 { parts.append(counted(sidecars, "JSON sidecar")) }
        return parts.isEmpty ? nil : joinedList(parts)
    }
}

extension LeftOut {
    init(event value: Any?) {
        let fields = value as? [String: Any] ?? [:]
        self.init(folders: PatientRow.list(fields["patients"]), folderCount: eventCount(fields["patient_folders"]) ?? 0,
                  unsupported: (fields["unsupported_types"] as? [String: Any] ?? [:]).values.reduce(0) { $0 + (eventCount($1) ?? 0) },
                  annotated: eventCount(fields["annotated"]) ?? 0, rawData: eventCount(fields["raw_data"]) ?? 0, sidecars: eventCount(fields["sidecars"]) ?? 0)
    }
}

/// One place of a problem report. The engine has hidden names and numbers in the text; it gives the path only if nothing in it had to be hidden.
struct ProblemPlace: Identifiable, Equatable {
    let id: Int
    let kind: String
    let place: String
    let files: Int
    let patient: String
    let path: String?
    var text: String { files > 1 ? "\(place) (\(counted(files, "file")))" : place }

    static func list(_ value: Any?) -> [ProblemPlace] {
        (value as? [Any] ?? []).enumerated().compactMap { index, item in
            guard let fields = item as? [String: Any], let place = fields["place"] as? String, !place.isEmpty,
                  let patient = fields["patient"] as? String else { return nil }
            return ProblemPlace(id: index, kind: fields["kind"] as? String ?? "", place: place, files: eventCount(fields["files"]) ?? 0,
                                patient: patient, path: fields["path"] as? String)
        }
    }
}

/// The text labels kept in a completed output. Held in memory only.
struct KeptLabels: Equatable {
    struct Label: Identifiable, Equatable {
        let id: Int
        let attribute: String
        let text: String
        let files: Int
        let patients: Int
        /// Numbers of patient folders of the output, at most 20; `patients` counts them all.
        var folders: [String] = []
        /// What a search looks in, made once so that 100,000 labels stay quick to filter.
        var key = ""
        var folderText: String {
            let named = folders.prefix(3).joined(separator: ", ")
            return folders.isEmpty || patients <= min(folders.count, 3) ? named : named + " and \(patients - min(folders.count, 3)) more"
        }
    }
    var labels: [Label]
    var complete: Bool
    /// Says so when labels are missing from the list.
    var warning: String? {
        complete ? nil : "Incomplete: only \(counted(labels.count, "label")) of this output could be listed. The others were not."
    }
    func matching(_ search: String) -> [Label] {
        guard !search.isEmpty else { return labels }
        let needle = KeptLabels.searchKey(search)
        return labels.filter { ($0.key as NSString).range(of: needle, options: .literal).location != NSNotFound }
    }
    static func searchKey(_ text: String) -> String {
        text.folding(options: .caseInsensitive, locale: nil).precomposedStringWithCanonicalMapping
    }
    /// Tab-separated text for a spreadsheet.
    var table: String {
        let rows = labels.map { label in
            [label.attribute, label.text, "\(label.files)", "\(label.patients)",
             label.folders.joined(separator: ", ") + (label.patients > label.folders.count && !label.folders.isEmpty ? " and \(label.patients - label.folders.count) more" : "")]
                .map { $0.components(separatedBy: .controlCharacters).joined(separator: " ") }.joined(separator: "\t")
        }
        return ((warning.map { [$0] } ?? []) + ["Attribute\tText\tFiles\tPatients\tFolders"] + rows).joined(separator: "\n") + "\n"
    }
}

extension KeptLabels {
    init(event: [String: Any], firstID: Int = 0) {
        let items = event["labels"] as? [Any] ?? []
        labels = items.enumerated().compactMap { index, item in
            guard let fields = item as? [String: Any], let attribute = fields["attribute"] as? String, let text = fields["text"] as? String else { return nil }
            let folders = (fields["folders"] as? [Any] ?? []).compactMap { $0 as? String }
            return Label(id: firstID + index, attribute: attribute, text: text, files: eventCount(fields["files"]) ?? 0, patients: eventCount(fields["patients"]) ?? 0,
                         folders: folders, key: KeptLabels.searchKey(([attribute, text] + folders).joined(separator: "\n")))
        }
        complete = event["complete"] as? Bool == true && labels.count == items.count
    }
}

/// Joins the parts of a long label list (`part`, `parts`). The list counts only if every part came, in order.
struct KeptLabelParts {
    private var list = KeptLabels(labels: [], complete: true)
    private var next = 1
    private var parts = 0
    mutating func add(_ event: [String: Any]) -> KeptLabels? {
        // An event without these fields is the whole list.
        let whole = event["part"] == nil && event["parts"] == nil
        guard let part = whole ? 1 : eventCount(event["part"]), let count = whole ? 1 : eventCount(event["parts"]) else {
            self = KeptLabelParts(); return nil
        }
        if part == 1 { self = KeptLabelParts(); parts = count }
        guard part == next, count == parts, part <= count else { self = KeptLabelParts(); return nil }
        let received = KeptLabels(event: event, firstID: list.labels.last.map { $0.id + 1 } ?? 0)
        list.labels += received.labels
        list.complete = list.complete && received.complete
        next += 1
        guard part == count else { return nil }
        defer { self = KeptLabelParts() }
        return list
    }
}

/// Images whose b-values or directions stand only in private attributes that the engine removes.
func diffusionNote(_ count: Int) -> String? {
    count > 0 ? "Some diffusion values, such as directions, are missing from the output for \(counted(count, "image")): the scanner stored them only as private data that is removed." : nil
}

/// Mosaic images whose number of slices stands only in private data that the engine removes.
func mosaicNote(_ count: Int) -> String? {
    guard count > 0 else { return nil }
    let one = count == 1
    return "\(counted(count, "mosaic image")) \(one ? "lacks" : "lack") the number of slices \(one ? "it is" : "they are") made of: the scanner stored it only as private data that is removed. Converters cannot split \(one ? "it" : "them")."
}

/// Patient folders whose number their own files record (`record_numbers`), so that a real number would be in the output.
func recordNumberNote(_ folders: [String]) -> String? {
    guard !folders.isEmpty else { return nil }
    let one = folders.count == 1
    let named = joinedList(folders.count > 4 ? folders.prefix(4) + ["\(folders.count - 4) more"] : folders)
    return "\(counted(folders.count, "patient folder")) \(one ? "is named with a number that its files record" : "are named with a number that their files record"), "
        + "such as the patient ID: \(named). \(one ? "This number" : "These numbers") will be in the output."
}

/// What keeping time intervals does to the batch (`time_intervals`).
struct TimeIntervals: Equatable {
    var moved = 0
    var notMoved = 0
    var valuesNotKept = 0
    /// What is lost in spite of it.
    func notes(past: Bool) -> [String] {
        var notes: [String] = []
        if notMoved > 0 {
            notes.append("\(counted(notMoved, "patient folder")) \(past ? "kept" : "will keep") no dates (no usable date, or an age above 89 could be worked out).")
        }
        if valuesNotKept > 0 {
            let verb = past ? (valuesNotKept == 1 ? "was left" : "were left") : "will be"
            notes.append("\(counted(valuesNotKept, "date or time", "dates or times")) \(verb) empty (incomplete, not valid, or around midnight).")
        }
        return notes
    }
}

extension TimeIntervals {
    init?(event value: Any?) {
        guard let fields = value as? [String: Any] else { return nil }
        self.init(moved: eventCount(fields["folders_moved"]) ?? 0, notMoved: eventCount(fields["folders_not_moved"]) ?? 0,
                  valuesNotKept: eventCount(fields["values_not_kept"]) ?? 0)
    }
}

/// Images of dynamic series whose time steps stand only in clock times (`time_steps_removed`).
func timeStepsNote(_ count: Int, past: Bool, keptIntervals: Bool) -> String? {
    guard count > 0 else { return nil }
    return "The time steps of a dynamic series \(past ? "were" : "will be") lost for \(counted(count, "image")), because they \(past ? "were" : "are") stored only as clock times."
        + (keptIntervals ? "" : " Keep time intervals to keep them.")
}

let intervalWarning = "Dates are moved by a secret number of days for each patient. Times count from the first of each day. Anyone who knows one real date can work out the others."
let acceptedTypes = "Accepts MR, CT, RTSTRUCT, RT Dose and RT Plan files and registrations (REG)."
let projectKeyExplanation = "Files get the same new UIDs in every batch that uses this key, so later scans and contours fit earlier ones. Keep the key private and backed up, never with the output."

/// Writes a new project key that only its owner can read. Never replaces a file. Returns what went wrong.
func writeProjectKey(to url: URL) -> String? {
    var bytes = [UInt8](repeating: 0, count: 32)
    guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { return "No random key could be made, so no file was written." }
    let line = Data(("DICOM-Anonymizer-Project-Key-1 " + bytes.map { String(format: "%02x", $0) }.joined() + "\n").utf8)
    let descriptor = Darwin.open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, mode_t(0o600))
    guard descriptor >= 0 else {
        return errno == EEXIST ? "An existing key must not be overwritten. Choose a new file name." : "The key file could not be created. Choose another location."
    }
    // The mode is set again because the process mask may have taken more away.
    let written = fchmod(descriptor, 0o600) == 0 && line.withUnsafeBytes { Darwin.write(descriptor, $0.baseAddress, $0.count) } == line.count && fsync(descriptor) == 0
    let closed = Darwin.close(descriptor) == 0
    if written && closed { return nil }
    unlink(url.path)        // only the incomplete file made just now
    return "The key file could not be written. Choose another location."
}

struct CompletionSummary: Equatable {
    let patients: Int
    let files: Int
    let excluded: Int
    let output: URL
    let elapsed: TimeInterval
    var sidecars: Int? = nil
    var auditedSidecars: Int? = nil
    var leftOut: String? = nil
    var maskedLabels = 0
    /// References of structure sets to images that are not in the output, counted for each structure set.
    var missingImages = 0
    var lostDiffusion = 0
    var lostMosaics = 0
    var keptIntervals = false
    var intervals: TimeIntervals? = nil
    var lostTimeSteps = 0
    var usedProjectKey = false
    /// What to know about this output besides the counts.
    var notes: [String] {
        var notes: [String] = []
        if let leftOut { notes.append("Left out: \(leftOut).") }
        if maskedLabels > 0 { notes.append("Names, numbers or dates were replaced in \(counted(maskedLabels, "label")).") }
        if missingImages > 0 { notes.append("Structure sets contain \(counted(missingImages, "reference")) to images that are not in the output.") }
        if let note = diffusionNote(lostDiffusion) { notes.append(note) }
        if let note = timeStepsNote(lostTimeSteps, past: true, keptIntervals: keptIntervals) { notes.append(note) }
        if let note = mosaicNote(lostMosaics) { notes.append(note) }
        if let intervals {
            if intervals.moved > 0 {
                notes.append("Dates were moved in \(counted(intervals.moved, "patient folder"))."
                             + (usedProjectKey ? "" : " Process later scans together with the earlier ones, or use a project key; another run uses other numbers."))
            }
            notes += intervals.notes(past: true)
        }
        if usedProjectKey { notes.append("UIDs were made with your project key.") }
        return notes
    }
    var sidecarDetail: String? {
        guard let sidecars, let auditedSidecars else { return nil }
        return "\(counted(sidecars, "JSON sidecar")) cleaned · \(auditedSidecars.formatted()) checked"
    }
}

// Engine JSON integers arrive as NSNumber; accept only whole, non-negative numbers
// and ignore anything else so new or changed fields cannot crash the UI.
func eventCount(_ value: Any?) -> Int? {
    guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
    let double = number.doubleValue
    guard double.isFinite, double >= 0, double <= Double(Int32.max), double == double.rounded() else { return nil }
    return number.intValue
}

func elapsedText(_ interval: TimeInterval) -> String {
    let seconds = max(0, Int(interval.rounded()))
    return seconds >= 3600
        ? String(format: "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
        : String(format: "%d:%02d", seconds / 60, seconds % 60)
}

/// The time left in the present step, from what it has done since its first count. Nothing while that says too little.
func remainingText(elapsed: TimeInterval, done: Int, start: Int, total: Int) -> String? {
    guard elapsed >= 20, done < total, done - start >= max(20, total / 20) else { return nil }
    let seconds = elapsed * Double(total - done) / Double(done - start)
    guard seconds >= 60 else { return "less than a minute left in this step" }
    let minutes = Int((seconds / 60).rounded(.up))
    return "about " + (minutes < 60 ? "\(minutes) min" : "\(minutes / 60) h \(minutes % 60) min") + " left in this step"
}

/// Whether a file at `url` would be in `folder` or below it, also by way of links. Folders are compared by their identity on disk.
func isInside(_ url: URL, _ folder: URL) -> Bool {
    guard let wanted = InterruptionRecovery.identity(folder.resolvingSymlinksInPath()) else { return false }
    let places = [url.resolvingSymlinksInPath().deletingLastPathComponent(), url.deletingLastPathComponent().resolvingSymlinksInPath()]
    return places.contains { place in
        var current = place.standardizedFileURL
        while true {
            if let found = InterruptionRecovery.identity(current), found == wanted { return true }
            if current.path == "/" { return false }
            current.deleteLastPathComponent()
        }
    }
}

// Framing is independent of JSON and retains partial UTF-8 bytes across reads.
struct EngineEventStream {
    private var pending = Data()
    private var discarding = false
    private let maxFrameBytes: Int
    var bufferedByteCount: Int { pending.count }

    init(maxFrameBytes: Int = 8 * 1024 * 1024) {
        self.maxFrameBytes = max(1, maxFrameBytes)
    }

    mutating func append(_ chunk: Data) -> [Data] {
        var lines: [Data] = []
        var cursor = chunk.startIndex
        while cursor < chunk.endIndex {
            let newline = chunk[cursor...].firstIndex(of: 10)
            let end = newline ?? chunk.endIndex
            if !discarding {
                let count = chunk.distance(from: cursor, to: end)
                if count > maxFrameBytes - pending.count {
                    pending.removeAll(keepingCapacity: false)
                    discarding = true
                    // A bounded invalid JSON marker enters the existing malformed
                    // protocol path. Never retain or display the oversized data.
                    lines.append(Data([0]))
                } else {
                    pending.append(contentsOf: chunk[cursor..<end])
                }
            }
            guard let newline else { break }
            if discarding {
                discarding = false
            } else {
                lines.append(pending)
                pending = Data()
            }
            cursor = chunk.index(after: newline)
        }
        return lines
    }
    mutating func finish() -> [Data] {
        discarding = false
        guard !pending.isEmpty else { return [] }
        let tail = pending; pending.removeAll()
        return [tail]
    }
}

@MainActor
final class EngineEventDelivery {
    private(set) var malformed = false
    private(set) var sawComplete = false
    private(set) var sawError = false
    private(set) var terminalConflict = false
    private var completionCounts: [String: Int] = [:]
    private var lastError: [String: Any]?
    private let checking: Bool

    init(checking: Bool = false) { self.checking = checking }

    private func terminal(_ json: [String: Any], name: String) {
        if name == "complete" {
            if sawError { terminalConflict = true }
            for key in ["processed", "total_files", "patients", "excluded_files", "audited_files",
                        "sidecar_files", "sidecar_audited_files"] {
                guard let value = eventCount(json[key]) else { continue }
                if let prior = completionCounts[key], prior != value { terminalConflict = true }
                completionCounts[key] = value
            }
            sawComplete = true
        } else if name == "error" {
            if sawComplete { terminalConflict = true }
            sawError = true
            // Retain cleanup ownership information even if a later generic error
            // omits it. This remains one bounded event, not an event history.
            if lastError?["cleanup_failed"] as? Bool != true || json["cleanup_failed"] as? Bool == true {
                lastError = json
            }
        }
    }

    private func advances(_ previous: [String: Any], _ next: [String: Any]) -> Bool {
        guard let name = previous["event"] as? String, name == next["event"] as? String else { return false }
        let keys: [String]
        switch name {
        case "scan_progress", "sidecar_scan_progress": keys = ["files_examined", "folders_examined"]
        case "progress", "sidecar_progress": keys = ["processed"]
        case "audit_progress", "sidecar_audit_progress": keys = ["audited_files"]
        default: return false
        }
        if keys.count == 1 {
            guard let oldTotal = eventCount(previous["total_files"]),
                  let newTotal = eventCount(next["total_files"]), oldTotal == newTotal else { return false }
        }
        return keys.allSatisfy { key in
            guard let old = eventCount(previous[key]), let new = eventCount(next[key]) else { return false }
            return new >= old
        }
    }

    func deliver(_ lines: [Data], event: ([String: Any]) -> Void) {
        var progress: [String: Any]?
        for line in lines {
            if line.allSatisfy({ [9, 13, 32].contains($0) }) { continue }
            guard let object = try? JSONSerialization.jsonObject(with: line),
                  let json = object as? [String: Any],
                  let name = json["event"] as? String, !name.isEmpty else {
                if let progress { event(progress) }
                progress = nil; malformed = true
                continue
            }
            if let previous = progress, advances(previous, json) {
                progress = json
            } else {
                if let previous = progress { event(previous) }
                progress = json
            }
            terminal(json, name: name)
        }
        if let progress { event(progress) }
    }

    func finish(code: Int32, cancelled: Bool, event: ([String: Any]) -> Void,
                finished: (Int32, Bool) -> Void) {
        if sawComplete && code != 0 { terminalConflict = true }
        if checking && (terminalConflict || (malformed && (!sawError || sawComplete))) {
            // A check writes nothing, so there is no output to look for.
            event(["event": "error", "protocol_failure": true, "message": "The engine's answer could not be read. Check the batch again."])
        } else if terminalConflict {
            var failure = lastError ?? ["event": "error"]
            let detail = (failure["message"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            let recovery = "Completion could not be confirmed. Check the output location before retrying; a completed batch may already be present."
            failure["message"] = detail.map { $0 + " " + recovery } ?? recovery
            failure["output_published"] = true
            failure["protocol_failure"] = true
            event(failure)
        } else if malformed && (!sawError || sawComplete) {
            // A valid complete event means publication happened. Without a safe
            // engine error, the output state is also uncertain: never claim no output.
            event(["event": "error", "output_published": true, "protocol_failure": true,
                   "message": "The engine response could not be fully read. Check the batch and output location before retrying; completed output may already be present."])
        }
        finished((malformed || terminalConflict || sawError) && code == 0 ? 1 : code, cancelled)
    }
}

// All blocking process I/O stays on one background queue. The lock only protects
// process ownership/cancellation; UI events are delivered in order on the main queue.
final class EngineRunner: @unchecked Sendable {
    private let lock = NSLock()
    private var process: Process?
    private var cancelled = false
    private let command: (@Sendable ([String]) -> (URL, [String])?)?
    private let maxFrameBytes: Int

    // Production resolves only the bundled interpreter. Headless integration
    // checks inject a synthetic worker through the same process/pipe path.
    init(command: (@Sendable ([String]) -> (URL, [String])?)? = nil,
         maxFrameBytes: Int = 8 * 1024 * 1024) {
        self.command = command
        self.maxFrameBytes = maxFrameBytes
    }

    func cancel() {
        lock.lock()
        if cancelled { lock.unlock(); return }
        cancelled = true
        if let process, process.isRunning { process.terminate() }
        lock.unlock()
    }

    /// Ends an engine that does not react to Cancel. Only the user asks for this.
    func forceStop() {
        lock.lock()
        cancelled = true
        if let process, process.isRunning { kill(process.processIdentifier, SIGKILL) }
        lock.unlock()
    }

    func start(arguments: [String], event: @escaping @MainActor @Sendable ([String: Any]) -> Void,
               finished: @escaping @MainActor @Sendable (Int32, Bool) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            let executable: URL
            let workerArguments: [String]
            if let command {
                guard let selected = command(arguments) else {
                    DispatchQueue.main.async { finished(1, false) }; return
                }
                (executable, workerArguments) = selected
            } else {
                guard let resources = Bundle.main.resourceURL else {
                    DispatchQueue.main.async { event(["event": "error", "message": "The app resources are missing. Reinstall the app and retry."]); finished(1, false) }
                    return
                }
                executable = resources.appendingPathComponent("python/bin/python3")
                guard FileManager.default.isExecutableFile(atPath: executable.path) else {
                    DispatchQueue.main.async { event(["event": "error", "message": "The bundled Python runtime is missing. Reinstall the app from the official release."]); finished(1, false) }
                    return
                }
                workerArguments = ["-I", "-B", "-u", resources.appendingPathComponent("bootstrap.py").path] + arguments
            }
            let task = Process()
            let pipe = Pipe()
            task.executableURL = executable
            task.arguments = workerArguments
            task.standardOutput = pipe
            // Raw library diagnostics can include original identifiers or filenames.
            // The engine emits safe, structured errors on stdout instead.
            task.standardError = FileHandle.nullDevice
            task.standardInput = FileHandle.nullDevice
            lock.lock()
            if cancelled { lock.unlock(); DispatchQueue.main.async { finished(130, true) }; return }
            process = task
            do { try task.run() } catch {
                process = nil; lock.unlock()
                DispatchQueue.main.async { event(["event": "error", "message": "The anonymization engine could not start. Reinstall the app and retry."]); finished(1, false) }
                return
            }
            lock.unlock()
            var stream = EngineEventStream(maxFrameBytes: maxFrameBytes)
            let checking = arguments.contains("--scan")
            let delivery = DispatchQueue.main.sync { EngineEventDelivery(checking: checking) }
            while true {
                let chunk = pipe.fileHandleForReading.availableData
                if chunk.isEmpty { break }
                let lines = stream.append(chunk)
                // At most one delivery batch is outstanding. Backpressure stays
                // on this I/O worker, not on the main actor or an unbounded queue.
                if !lines.isEmpty {
                    DispatchQueue.main.sync { delivery.deliver(lines, event: event) }
                }
            }
            let tail = stream.finish()
            if !tail.isEmpty { DispatchQueue.main.sync { delivery.deliver(tail, event: event) } }
            task.waitUntilExit()
            lock.lock(); process = nil; let stopped = cancelled; lock.unlock()
            let code = task.terminationStatus
            DispatchQueue.main.async { delivery.finish(code: code, cancelled: stopped, event: event, finished: finished) }
        }
    }
}

/// A recovery record as it was when its notice was shown.
struct RecoveryRecordHandle: Sendable {
    let url: URL
    let identity: InterruptionRecovery.RecordIdentity
}

struct InterruptionNotice: Sendable {
    let message: String
    let location: URL
    let ownedStaging: Bool
    let publicationPossible: Bool
    /// The records behind this notice that Dismiss may remove, and the incomplete folders it names.
    var records: [RecoveryRecordHandle] = []
    var stagingFolders: [URL] = []
}

struct InterruptionScan: Sendable {
    let notice: InterruptionNotice?
    let hasLiveOwners: Bool
    let hasPendingLocations: Bool
    let unavailableDirectory: URL?
    let directoryMissing: Bool

    init(notice: InterruptionNotice?, hasLiveOwners: Bool, hasPendingLocations: Bool = false,
         unavailableDirectory: URL? = nil, directoryMissing: Bool = false) {
        self.notice = notice
        self.hasLiveOwners = hasLiveOwners
        self.hasPendingLocations = hasPendingLocations
        self.unavailableDirectory = unavailableDirectory
        self.directoryMissing = directoryMissing
    }
}

// Records are local operational state, never part of a batch report or upload.
enum InterruptionRecovery {
    enum Acknowledgement { case notRequested, retired, unresolved }
    static var directory: URL? {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
            .appendingPathComponent("DICOM Anonymizer/Operations", isDirectory: true)
    }
    static func identity(_ url: URL) -> (UInt64, UInt64)? {
        guard let values = try? url.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey]),
              values.isSymbolicLink == false, values.isDirectory == true,
              let attributes = try? FileManager.default.attributesOfItem(atPath: url.path),
              let device = attributes[.systemNumber] as? NSNumber,
              let inode = attributes[.systemFileNumber] as? NSNumber else { return nil }
        return (device.uint64Value, inode.uint64Value)
    }
    struct RecordSnapshot {
        let identity: RecordIdentity
        let entry: [String: Any]
    }
    static func snapshot(_ url: URL, afterOpen: () -> Void = {},
                         afterRead: () -> Void = {}) -> RecordSnapshot? {
        // A nonblocking, no-follow open also avoids waiting on a replaced FIFO.
        let descriptor = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard descriptor >= 0 else { return nil }
        defer { Darwin.close(descriptor) }
        var before = stat()
        guard fstat(descriptor, &before) == 0, let identity = recordIdentity(before),
              identity.size > 0, identity.size <= 65536 else { return nil }
        afterOpen()
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while data.count <= 65536 {
            let count = Darwin.read(descriptor, &buffer, min(buffer.count, 65537 - data.count))
            if count < 0 { if errno == EINTR { continue }; return nil }
            if count == 0 { break }
            data.append(contentsOf: buffer.prefix(count))
        }
        afterRead()
        var after = stat()
        guard data.count == identity.size, data.count <= 65536,
              fstat(descriptor, &after) == 0, recordIdentity(after) == identity,
              recordIdentity(url) == identity,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let schema = eventCount(json["schema"]), schema == 1,
              let operationID = json["operation_id"] as? String, UUID(uuidString: operationID) != nil,
              let phase = json["phase"] as? String,
              ["started", "allocated", "publishing", "published", "cleaned"].contains(phase),
              let output = json["output"] as? String, output.hasPrefix("/"),
              eventCount(json["pid"]) != nil else { return nil }
        return RecordSnapshot(identity: identity, entry: json)
    }
    static func record(_ url: URL) -> [String: Any]? {
        snapshot(url)?.entry
    }
    static func matches(_ url: URL, _ record: [String: Any]) -> Bool {
        guard let actual = identity(url), let device = record["device"] as? NSNumber,
              let inode = record["inode"] as? NSNumber else { return false }
        return actual.0 == device.uint64Value && actual.1 == inode.uint64Value
    }
    static func inspect(_ url: URL, ownerIsRunning: (Int) -> Bool = { pid in
        guard pid > 0, pid <= Int(Int32.max) else { return false }
        return kill(pid_t(pid), 0) == 0 || errno == EPERM
    }) -> InterruptionNotice? {
        guard let snapshot = snapshot(url) else { return nil }
        return inspect(snapshot.entry, ownerIsRunning: ownerIsRunning)
    }
    static func inspect(_ record: [String: Any], ownerIsRunning: (Int) -> Bool) -> InterruptionNotice? {
        guard let phase = record["phase"] as? String,
              ["started", "allocated", "publishing", "published"].contains(phase),
              let outputPath = record["output"] as? String, outputPath.hasPrefix("/") else { return nil }
        if let pid = record["pid"] as? Int, ownerIsRunning(pid) { return nil }
        let output = URL(fileURLWithPath: outputPath).standardizedFileURL
        if ["publishing", "published"].contains(phase) && matches(output, record) {
            return InterruptionNotice(message: "Confirmed: the output folder matches the recorded staging identity. Unconfirmed: the app did not acknowledge completion, so this notice does not establish that the batch and report are ready to share. Next: review the output and its anonymization report before retrying; avoid creating a duplicate batch.", location: output, ownedStaging: false, publicationPossible: true)
        }
        if let path = record["staging"] as? String, path.hasPrefix("/") {
            let staging = URL(fileURLWithPath: path).standardizedFileURL
            if staging.deletingLastPathComponent() == output.deletingLastPathComponent(),
               staging.lastPathComponent.hasPrefix(".dicom-batch-"), matches(staging, record) {
                return InterruptionNotice(message: "Confirmed: the incomplete staging folder matches this operation’s recovery record. Unconfirmed: a completed batch at \(output.path). Next: inspect the staging folder shown here and the intended output before retrying. Nothing will be resumed or deleted automatically.", location: staging, ownedStaging: true, publicationPossible: false)
            }
        }
        let parent = output.deletingLastPathComponent()
        let parentValues = try? parent.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        let explanation: String
        if parentValues?.isDirectory != true || parentValues?.isSymbolicLink != false {
            explanation = "The output location could not be inspected as a regular folder. It may be disconnected, moved, or inaccessible. Next: reconnect or locate it, then inspect the intended output before retrying."
        } else if FileManager.default.fileExists(atPath: output.path) {
            explanation = "An item exists at the intended output, but its identity could not be confirmed as matching the recovery record. Its presence does not confirm this operation completed. Next: inspect that item and its report; do not treat it as this operation’s accepted output or delete it based on this notice."
        } else {
            explanation = "The output parent was identified as a folder, but the recorded staging and intended output could not be matched. A folder may have been moved, removed, or replaced. Next: inspect the output parent and locate any moved batch before retrying."
        }
        return InterruptionNotice(message: "Unconfirmed: this operation’s publication outcome. Intended output: \(output.path). \(explanation) No automatic cleanup was attempted.", location: parent, ownedStaging: false, publicationPossible: true)
    }
    struct RecordIdentity: Equatable, Sendable {
        let device: UInt64
        let inode: UInt64
        let size: UInt64
        let modifiedSeconds: Int
        let modifiedNanoseconds: Int
        let changedSeconds: Int
        let changedNanoseconds: Int
    }
    static func recordIdentity(_ value: stat) -> RecordIdentity? {
        guard value.st_mode & S_IFMT == S_IFREG, value.st_size >= 0 else { return nil }
        return RecordIdentity(device: UInt64(value.st_dev), inode: UInt64(value.st_ino),
                              size: UInt64(value.st_size),
                              modifiedSeconds: value.st_mtimespec.tv_sec,
                              modifiedNanoseconds: value.st_mtimespec.tv_nsec,
                              changedSeconds: value.st_ctimespec.tv_sec,
                              changedNanoseconds: value.st_ctimespec.tv_nsec)
    }
    static func recordIdentity(_ url: URL) -> RecordIdentity? {
        var value = stat()
        guard lstat(url.path, &value) == 0 else { return nil }
        return recordIdentity(value)
    }
    @discardableResult static func retire(_ url: URL, identity: RecordIdentity,
                                          remove: (URL) throws -> Void = { try FileManager.default.removeItem(at: $0) }) -> Bool {
        // Only the local record is removed. Never remove staging or output data.
        guard recordIdentity(url) == identity else { return false }
        do { try remove(url); return true } catch { return false }
    }
    struct NoticeAccumulator {
        // Reserve space for the total/omitted counts and recovery instructions.
        static let messageByteLimit = 16 * 1024
        static let detailLimit = 8
        private var details: [String] = []
        private var detailBytes = 0
        private var total = 0
        private var first: InterruptionNotice?
        private var ownedStaging = false
        private var publicationPossible = false
        // Only of notices whose details are shown, so that Dismiss removes nothing that was not seen.
        private var records: [RecoveryRecordHandle] = []
        private var stagingFolders: [URL] = []

        mutating func append(_ notice: InterruptionNotice) {
            total += 1
            ownedStaging = ownedStaging || notice.ownedStaging
            publicationPossible = publicationPossible || notice.publicationPossible
            if total > 1 { first = nil }
            guard details.count < Self.detailLimit else { return }
            let prefix = "\(total). "
            let location = notice.location.path
            let separator = details.isEmpty ? 0 : 2
            let available = Self.messageByteLimit - 512 - detailBytes - separator
            let fixedBytes = prefix.utf8.count + "\nLocation: ".utf8.count
            guard available >= fixedBytes,
                  notice.message.utf8.count <= available - fixedBytes,
                  location.utf8.count <= available - fixedBytes - notice.message.utf8.count else { return }
            // Never construct or retain an oversized detail, or clip a path.
            let detail = prefix + notice.message + "\nLocation: " + location
            detailBytes += separator + detail.utf8.count
            details.append(detail)
            records += notice.records
            stagingFolders += notice.stagingFolders
            if total == 1 { first = notice }
        }

        func notice(in directory: URL) -> InterruptionNotice? {
            guard total > 0 else { return nil }
            if total == 1, let first { return first }
            let noun = total == 1 ? "record needs" : "records need"
            var message = "\(total) previous batch recovery \(noun) review. Nothing will be resumed or deleted automatically.\n\n"
            message += details.joined(separator: "\n\n")
            let omitted = total - details.count
            if omitted > 0 {
                let remaining = omitted == 1 ? "record needs" : "records need"
                message += "\n\n\(omitted) additional recovery \(remaining) review. Details are limited; inspect the recovery location for every record before starting another batch."
            }
            return InterruptionNotice(message: message, location: directory,
                                      ownedStaging: ownedStaging, publicationPossible: publicationPossible,
                                      records: records, stagingFolders: stagingFolders)
        }
    }

    static func scan(in directory: URL, ownerIsRunning: (Int) -> Bool = { pid in
        guard pid > 0, pid <= Int(Int32.max) else { return false }
        return kill(pid_t(pid), 0) == 0 || errno == EPERM
    }, listDirectory: (URL) throws -> [URL] = {
        try FileManager.default.contentsOfDirectory(at: $0, includingPropertiesForKeys: nil)
    }) -> InterruptionScan {
        let files: [URL]
        do { files = try listDirectory(directory) }
        catch {
            let failure = error as NSError
            let missing = failure.domain == NSCocoaErrorDomain &&
                [NSFileNoSuchFileError, NSFileReadNoSuchFileError].contains(failure.code)
            return InterruptionScan(notice: nil, hasLiveOwners: false,
                                    unavailableDirectory: directory, directoryMissing: missing)
        }
        var notices = NoticeAccumulator()
        var hasLiveOwners = false
        var hasPendingLocations = false
        for file in files.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) where file.pathExtension == "json" {
            guard let snapshot = snapshot(file) else {
                notices.append(InterruptionNotice(message: "Unconfirmed: the operation described by recovery record \(file.lastPathComponent). This record could not be read safely, so no staging ownership or publication outcome can be established. Next: inspect the recovery location and any known output before retrying. No automatic cleanup was attempted.", location: directory, ownedStaging: false, publicationPossible: true))
                continue
            }
            let identity = snapshot.identity, entry = snapshot.entry
            if let pid = entry["pid"] as? Int, ownerIsRunning(pid) { hasLiveOwners = true; continue }
            if entry["phase"] as? String == "cleaned" {
                if !retire(file, identity: identity) {
                    notices.append(InterruptionNotice(message: "Unconfirmed: retirement of recovery record \(file.lastPathComponent). The record changed or could not be removed. Next: inspect the recovery location before retrying. No staging or output cleanup was attempted.", location: directory, ownedStaging: false, publicationPossible: true))
                    hasPendingLocations = true
                }
                continue
            }
            if var notice = inspect(entry, ownerIsRunning: { _ in false }) {
                notice.records = [RecoveryRecordHandle(url: file, identity: identity)]
                if notice.ownedStaging { notice.stagingFolders = [notice.location] }
                notices.append(notice)
                hasPendingLocations = true
            }
        }
        return InterruptionScan(notice: notices.notice(in: directory), hasLiveOwners: hasLiveOwners,
                                hasPendingLocations: hasPendingLocations)
    }
    static func firstNotice(in directory: URL, ownerIsRunning: (Int) -> Bool = { pid in
        guard pid > 0, pid <= Int(Int32.max) else { return false }
        return kill(pid_t(pid), 0) == 0 || errno == EPERM
    }) -> InterruptionNotice? {
        scan(in: directory, ownerIsRunning: ownerIsRunning).notice
    }
    /// What this run's record shows after the run ended without a confirmed result. The worker has exited, so its owner
    /// is not asked for: the process number may be in use again.
    enum Leftover {
        case staging(URL), output(URL)
        case removed, nothingWritten, unknown
    }
    static func leftover(_ journal: URL, output: URL, wroteNothing: Bool) -> (Leftover, RecoveryRecordHandle?) {
        guard let snapshot = snapshot(journal) else {
            // The engine saves the record before it creates any folder.
            var value = stat()
            let absent = lstat(journal.path, &value) != 0 && errno == ENOENT
            return (absent && wroteNothing ? .nothingWritten : .unknown, nil)
        }
        let handle = RecoveryRecordHandle(url: journal, identity: snapshot.identity)
        switch snapshot.entry["phase"] as? String {
        case "cleaned": return (.removed, handle)
        case "started": return (.nothingWritten, handle)
        default: break
        }
        guard let notice = inspect(snapshot.entry, ownerIsRunning: { _ in false }) else { return (.unknown, handle) }
        if notice.ownedStaging { return (.staging(notice.location), handle) }
        return (notice.location.path == output.standardizedFileURL.path ? .output(notice.location) : .unknown, handle)
    }
    @discardableResult static func acknowledge(_ journal: URL?, output: URL,
                                               remove: (URL) throws -> Void = { try FileManager.default.removeItem(at: $0) }) -> Acknowledgement {
        guard let journal else { return .notRequested }
        guard let snapshot = snapshot(journal) else { return .unresolved }
        let record = snapshot.entry
        guard record["phase"] as? String == "published",
              record["output"] as? String == output.path, matches(output, record) else { return .unresolved }
        // The worker has exited and each operation has a unique record path.
        return retire(journal, identity: snapshot.identity, remove: remove) ? .retired : .unresolved
    }
}

enum BatchProblem { case input, output, processing, report }
enum OutputIssue: String { case space, permissions, unavailable, conflict, unknown }
enum BatchProcessingPhase { case writing, auditing, finalizing }
enum SidecarProcessingPhase { case writing, auditing }

struct ErrorDetails {
    let version: String
    let build: String
    let phase: String
    let category: String
    let outcome: String
    let message: String

    var text: String {
        func label(_ value: String) -> String {
            value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "unknown" : value
        }
        return "DICOM Anonymizer \(label(version)) (build \(label(build)))\nOperation: \(phase)\nCategory: \(category)\nOutcome: \(outcome)\n\n\(message)"
    }
}

@MainActor
final class BatchModel: ObservableObject {
    // ObservableObject instead of Observation, because the app supports macOS 13.
    @Published var source: URL?
    @Published var outputParent: URL?
    /// The folders accepted by the last check that included them. A run that leaves a folder out keeps its row.
    @Published var patients: [PatientRow] = [] { didSet { arrangeRows() } }
    @Published private(set) var leftOut = LeftOut() { didSet { arrangeRows() } }
    /// Every patient folder, left out or not, in the order of the Finder.
    @Published private(set) var patientRows: [PatientRow] = []
    private var accepted: Set<String> = []
    @Published var total = 0
    @Published var processed = 0
    @Published private(set) var processingPhase: BatchProcessingPhase = .writing
    @Published private(set) var auditedFiles = 0
    @Published private(set) var auditTotalFiles = 0
    @Published var excluded = 0
    @Published private(set) var cleanJSONSidecars = false
    /// Neither option is saved. The key stays for the session, because one key serves many batches.
    @Published private(set) var keepIntervals = false
    @Published private(set) var projectKey: URL?
    @Published private(set) var projectKeyNote: String?
    @Published private(set) var timeIntervals: TimeIntervals?
    @Published private(set) var lostTimeSteps = 0
    @Published private(set) var sidecarFiles = 0
    @Published private(set) var processedSidecars = 0
    @Published private(set) var auditedSidecars = 0
    @Published private(set) var sidecarPhase: SidecarProcessingPhase?
    @Published var activePatient: String?
    @Published var busy = false
    @Published var scanning = false
    @Published private(set) var examiningInput = false
    @Published private(set) var scanFilesExamined = 0
    @Published private(set) var scanFoldersExamined = 0
    @Published private(set) var checkingSidecars = false
    @Published private(set) var sidecarFilesExamined = 0
    @Published private(set) var sidecarFoldersExamined = 0
    @Published var ready = false
    @Published var status = "Choose a batch folder to begin."
    @Published var errorMessage: String?
    @Published var problem: BatchProblem = .processing
    @Published var problemURL: URL?
    @Published private(set) var cancelling = false
    @Published private(set) var cleanupIncomplete = false
    @Published private(set) var outputIssue: OutputIssue?
    @Published var completedOutput: URL?
    @Published var runStarted: Date?
    @Published var summary: CompletionSummary?
    @Published private(set) var leaveOut = LeaveOut()
    /// The choices that the last check or run was started with.
    @Published private(set) var appliedLeaveOut = LeaveOut()
    @Published private(set) var leaveOutOffer: LeaveOutOffer?
    @Published private(set) var problemPlaces: [ProblemPlace] = []
    private var problemPlacesNotListed = 0
    @Published private(set) var keptLabels: KeptLabels?
    private var labelParts = KeptLabelParts()
    @Published var reviewingLabels = false
    /// The engine's readable account of the completed batch (`summary`). Held in memory until it is saved.
    @Published private(set) var summaryText: String?
    @Published var refusingSummaryPlace = false
    /// True while the output location is the one that the app took from a batch folder.
    private var outputDerived = false
    /// The first count of the present step, from which the time left is estimated.
    private var stepStart: (step: String, time: Date, done: Int)?
    /// The remembered output location while it cannot be reached.
    @Published private(set) var unavailableOutput: String?
    /// Why the last dropped or chosen item was not taken, while the present batch stays.
    @Published private(set) var selectionNote: String?
    @Published var confirmingCancel = false
    @Published var confirmingRecordNumbers = false
    @Published var confirmingDismiss = false
    @Published private(set) var canForceStop = false
    @Published private(set) var recordNumbers: [String] = []
    @Published private(set) var lostMosaics = 0
    private var problemRecords: [RecoveryRecordHandle] = []
    private var problemStaging: [URL] = []
    private var forced = false
    private var runNumber = 0
    private let forceStopDelay: TimeInterval
    private var runner: EngineRunner?
    private var lastOperationPhase: String?
    private var workerProtocolFailure = false
    private var diagnosticWorkerContext = false
    private var finishingWorker = false
    static let outputDefaultsKey = "OutputParentPath"

    private let defaults: UserDefaults
    private var activeJournal: URL?
    private var interruptionMessage: String?
    private var lastInspectedNotice: InterruptionNotice?
    private var recoveryDirectoryObserved = false
    private var acknowledgementWarning = false
    private var pendingAcknowledgementWarning: URL?
    private(set) var recoveryGeneration = UUID()
    private let removeRecoveryRecord: (URL) throws -> Void
    private var interruptionRefreshAllowed = true

    init(defaults: UserDefaults = .standard,
         removeRecoveryRecord: @escaping (URL) throws -> Void = { try FileManager.default.removeItem(at: $0) },
         forceStopDelay: TimeInterval = 15) {
        self.forceStopDelay = forceStopDelay
        self.defaults = defaults
        self.removeRecoveryRecord = removeRecoveryRecord
        if defaults === UserDefaults.standard, let directory = InterruptionRecovery.directory {
            refreshInterruptionRecords(in: directory)
        }
        // The last chosen output location stays remembered while its disk is away, but is not used until it is back.
        unavailableOutput = defaults.string(forKey: Self.outputDefaultsKey)
        recheckSavedOutput()
    }

    /// At launch, before each check and when the app becomes active.
    func recheckSavedOutput() {
        guard !busy, let path = unavailableOutput else { return }
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: path, isDirectory: &isDirectory), isDirectory.boolValue else { return }
        outputParent = URL(fileURLWithPath: path, isDirectory: true)
        unavailableOutput = nil; outputDerived = false
    }

    func beginRecoveryInspection() -> UUID {
        recoveryGeneration = UUID()
        return recoveryGeneration
    }

    private func refreshInterruptionRecords(in directory: URL) {
        let generation = beginRecoveryInspection()
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let snapshot = InterruptionRecovery.scan(in: directory)
            DispatchQueue.main.async {
                guard let self, self.receiveInterruptionScan(snapshot, generation: generation) else { return }
                let scheduledGeneration = self.recoveryGeneration
                // One pending refresh; no polling while a batch or newer action owns the area.
                DispatchQueue.main.asyncAfter(deadline: .now() + 30) { [weak self] in
                    guard let self, self.canRefreshInterruption, self.recoveryGeneration == scheduledGeneration else { return }
                    self.refreshInterruptionRecords(in: directory)
                }
            }
        }
    }
    private var canRefreshInterruption: Bool {
        interruptionRefreshAllowed && !busy && source == nil && summary == nil && (errorMessage == nil || interruptionMessage != nil)
    }
    @discardableResult func receiveInterruptionScan(_ snapshot: InterruptionScan, generation: UUID? = nil) -> Bool {
        if let generation, generation != recoveryGeneration { return false }
        guard canRefreshInterruption else { return false }
        // Consume the token before applying state. Duplicate delivery is stale too.
        recoveryGeneration = UUID()
        if let directory = snapshot.unavailableDirectory {
            // An absent Operations folder is normal before the first batch.
            // Once a notice exists, absence cannot establish its resolution.
            if snapshot.directoryMissing && !recoveryDirectoryObserved && interruptionMessage == nil { return false }
            let prior = lastInspectedNotice
            let retained = prior.map { "\n\nLast available recovery notice:\n\($0.message)\nLocation: \($0.location.path)" } ?? ""
            clearProblem(invalidateRecovery: false)
            presentInterruption(InterruptionNotice(
                message: "Recovery records could not be inspected. This does not establish that previous recovery issues are resolved. Restore access to the recovery location; no batch data was changed." + retained,
                location: directory, ownedStaging: false, publicationPossible: true))
            lastInspectedNotice = prior
            return true
        }
        recoveryDirectoryObserved = true
        if interruptionMessage != nil {
            clearProblem(invalidateRecovery: false); publishedWithoutConfirmation = false; status = idleStatus
        }
        if let notice = snapshot.notice { presentInterruption(notice) }
        lastInspectedNotice = snapshot.notice
        return snapshot.hasLiveOwners || snapshot.hasPendingLocations
    }

    private func isDirectory(_ url: URL) -> Bool {
        var directory: ObjCBool = false
        return url.isFileURL && FileManager.default.fileExists(atPath: url.path, isDirectory: &directory) && directory.boolValue
    }

    @discardableResult private func validateOutput(_ url: URL) -> Bool {
        guard isDirectory(url) else {
            if !cleanupIncomplete {
                outputIssue = .unavailable
                presentProblem(.output, message: "The output location is no longer an accessible folder.", url: url)
            }
            return false
        }
        return true
    }

    func setOutputParent(_ url: URL) {
        guard !busy, validateOutput(url) else { return }
        // A deliberate location choice owns the recovery area, including a
        // successful choice that leaves no error for the delayed-scan guard.
        interruptionRefreshAllowed = false
        recoveryGeneration = UUID()
        outputParent = url.standardizedFileURL
        unavailableOutput = nil; selectionNote = nil; outputDerived = false
        defaults.set(url.standardizedFileURL.path, forKey: Self.outputDefaultsKey)
        // A warning about an incomplete folder stays until it is dismissed.
        if problem == .output && !cleanupIncomplete { clearProblem(); status = idleStatus }
    }
    private var scanReceived = false
    private var completeReceived = false
    private var completedSidecars: Int?
    private var completedSidecarAudits: Int?
    private var completedLeftOut: String?
    private var completedMaskedLabels = 0
    private var completedMissingImages = 0
    private var completedLostDiffusion = 0
    private var completedLostMosaics = 0
    private var completedIntervals: TimeIntervals?
    private var completedTimeSteps = 0
    private var completedWithProjectKey = false
    @Published private(set) var lostDiffusion = 0
    private var engineResponded = false
    private var activity: NSObjectProtocol?
    private var terminationReply: ((Bool) -> Void)?
    private var activeOutput: URL?
    private var engineCancelled = false
    private var publishedWithoutConfirmation = false
    private var openPanel: NSSavePanel?          // also the open panel, which is one

    func selectSource(_ url: URL) {
        guard !busy else { return }
        guard isDirectory(url) else {
            rejectSource(url, message: "The selected item is not an accessible folder. Choose the parent folder containing numerical patient subfolders.")
            return
        }
        if !cleanupIncomplete { clearProblem() }
        selectionNote = nil; projectKeyNote = nil
        leaveOut = LeaveOut()
        if source != nil { keepIntervals = false }
        source = url.standardizedFileURL
        // A location taken from an earlier batch folder follows the batch; a chosen or remembered one stays. With a warning
        // about an incomplete folder open, it stays until the warning is dismissed, because the warning shows it.
        if unavailableOutput == nil && (outputParent == nil || (outputDerived && !cleanupIncomplete)) {
            outputParent = url.deletingLastPathComponent(); outputDerived = true
        }
        // No check can start while a warning about an incomplete folder is open; nothing of the earlier batch stays.
        if cleanupIncomplete { forgetCheck() } else { scan() }
    }

    func chooseSource() {
        chooseFolder(title: "Choose the folder containing all patient folders") { self.selectSource($0) }
    }

    func chooseOutput() {
        chooseFolder(title: "Choose where to save the new anonymized batch") { self.setOutputParent($0) }
    }

    private func chooseFolder(title: String, completion: @escaping (URL) -> Void) {
        guard !busy, openPanel == nil else { return }
        let panel = NSOpenPanel()
        panel.title = title
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = true
        panel.prompt = "Choose Folder"
        present(panel, completion: completion)
    }

    private func present(_ panel: NSSavePanel, completion: @escaping (URL) -> Void) {
        openPanel = panel
        panel.begin { [weak self] result in
            Task { @MainActor in
                self?.openPanel = nil
                guard result == .OK, let url = panel.url else { return }
                completion(url)
            }
        }
    }

    func setCleanJSONSidecars(_ enabled: Bool) {
        guard !busy, enabled != cleanJSONSidecars else { return }
        cleanJSONSidecars = enabled
        // A finished run keeps its summary and labels; the next run checks the batch again.
        if summary != nil { return }
        sidecarFiles = 0; resetProcessingProgress(); ready = false
        if source != nil && !cleanupIncomplete { clearProblem(); scan() }
    }

    func setKeepIntervals(_ enabled: Bool) {
        guard !busy, enabled != keepIntervals else { return }
        keepIntervals = enabled
        // The last check's notes were for the other setting, also when a summary is kept.
        timeIntervals = nil; lostTimeSteps = 0
        if summary != nil { return }
        resetProcessingProgress(); ready = false
        if source != nil && !cleanupIncomplete { clearProblem(); scan() }
    }

    func chooseProjectKey() {
        guard !busy, openPanel == nil else { return }
        let panel = NSOpenPanel()
        panel.title = "Choose your project key"
        panel.message = projectKeyExplanation
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Choose Key"
        present(panel) { self.useProjectKey($0) }
    }
    func createProjectKey() {
        guard !busy, openPanel == nil else { return }
        let panel = NSSavePanel()
        panel.title = "Create a project key"
        panel.message = projectKeyExplanation
        panel.nameFieldStringValue = "DICOM Anonymizer project key.txt"
        panel.prompt = "Create Key"
        present(panel) { self.createProjectKey(at: $0) }
    }
    func createProjectKey(at url: URL) {
        // The panels stay open beside the window. A check takes no key, but a run that has started cannot get one.
        guard !busy || scanning else { projectKeyNote = "A run had started, so no key file was written and the run does not use a new key."; return }
        if let problem = writeProjectKey(to: url) { projectKeyNote = problem } else { useProjectKey(url) }
    }
    /// The engine reads and judges the file, at the next run.
    func useProjectKey(_ url: URL) {
        guard !busy || scanning else { projectKeyNote = "A run had started, so the chosen key was not taken and the run does not use it."; return }
        projectKey = url.standardizedFileURL; projectKeyNote = nil
    }
    func removeProjectKey() {
        guard !busy else { return }
        projectKey = nil; projectKeyNote = nil
    }

    func engineArguments(source: URL, output: URL?) -> [String] {
        var arguments = ["--source", source.path]
        if let output { arguments += ["--destination", output.path] }
        else { arguments.append("--scan") }
        if output != nil { arguments.append("--list-labels") }
        arguments += leaveOut.arguments
        if cleanJSONSidecars { arguments.append("--clean-json-sidecars") }
        if keepIntervals { arguments.append("--keep-intervals") }
        if output != nil, let projectKey { arguments += ["--project-key", projectKey.path] }     // a check makes no UIDs
        return arguments
    }

    /// The engine stops at a choice for a folder that is no longer in the batch. A check starts without such choices and
    /// shows the folders that are there now. A run keeps them and stops: the folder may be there under another number.
    private func forgetRemovedFolders(from source: URL) {
        guard isDirectory(source) else { return }
        leaveOut.patients = leaveOut.patients.filter { isDirectory(source.appendingPathComponent($0, isDirectory: true)) }
    }

    func scan() {
        recheckSavedOutput()
        guard canScan, let source else { return }
        forgetRemovedFolders(from: source)
        forgetCheck()
        launch(arguments: engineArguments(source: source, output: nil), isScan: true, output: nil)
    }

    private func forgetCheck() {
        resetProcessingProgress()
        patients = []; leftOut = LeftOut(); total = 0; excluded = 0; processed = 0; sidecarFiles = 0; lostDiffusion = 0; lostMosaics = 0
        timeIntervals = nil; lostTimeSteps = 0
        recordNumbers = []
        ready = false; completedOutput = nil; summary = nil; keptLabels = nil; summaryText = nil
    }

    /// The folders of the next run whose number is a real record number.
    var includedRecordNumbers: [String] { recordNumbers.filter { includes($0) } }

    func runArguments(source: URL, output: URL, acceptRecordNumbers: Bool) -> [String] {
        var arguments = engineArguments(source: source, output: output)
        // The answer holds for the folders that the question named, and the run for the folders in the list.
        if acceptRecordNumbers { arguments += includedRecordNumbers.map { "--accept-record-number=\($0)" } }
        let rows = includedRows
        if rows.allSatisfy({ $0.state != nil }) { arguments += rows.map { "--expect-folder=\($0.id)=\($0.state ?? "")" } }
        return arguments
    }

    func anonymize() {
        guard canAnonymize else { return }
        if includedRecordNumbers.isEmpty { startRun(acceptRecordNumbers: false) } else { confirmingRecordNumbers = true }
    }
    /// The answer holds for this one run.
    func confirmRecordNumbers() {
        confirmingRecordNumbers = false
        startRun(acceptRecordNumbers: true)
    }

    private func startRun(acceptRecordNumbers: Bool) {
        guard canAnonymize, let source, let outputParent, validateOutput(outputParent) else { return }
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyyMMdd_HHmmss"
        let output = outputParent.appendingPathComponent("Anonymized_" + formatter.string(from: Date()) + "_" + UUID().uuidString.prefix(6))
        processed = 0; completedOutput = nil; summary = nil
        launch(arguments: runArguments(source: source, output: output, acceptRecordNumbers: acceptRecordNumbers), isScan: false, output: output)
    }

    func beginRunState(isScan: Bool, output: URL?) {
        lastOperationPhase = nil
        workerProtocolFailure = false
        diagnosticWorkerContext = false
        pendingAcknowledgementWarning = nil
        resetProcessingProgress()
        examiningInput = true; scanFilesExamined = 0; scanFoldersExamined = 0
        checkingSidecars = false; sidecarFilesExamined = 0; sidecarFoldersExamined = 0
        activeOutput = output
        engineCancelled = false
        engineResponded = false
        publishedWithoutConfirmation = false
        forced = false; canForceStop = false; runNumber += 1
        confirmingCancel = false; confirmingRecordNumbers = false; confirmingDismiss = false
        selectionNote = nil
        if activity == nil {        // the Mac must not go to sleep in the middle of a batch
            activity = ProcessInfo.processInfo.beginActivity(options: .userInitiated, reason: "Processing a batch")
        }
        busy = true; scanning = isScan; cancelling = false; clearProblem()
        scanReceived = false; completeReceived = false
        completedSidecars = nil; completedSidecarAudits = nil
        completedLeftOut = nil; completedMaskedLabels = 0; completedMissingImages = 0; completedLostDiffusion = 0; completedLostMosaics = 0
        completedIntervals = nil; completedTimeSteps = 0; completedWithProjectKey = false
        keptLabels = nil; labelParts = KeptLabelParts(); summaryText = nil; refusingSummaryPlace = false
        reviewingLabels = false; appliedLeaveOut = leaveOut
        runStarted = isScan ? nil : Date()
        status = isScan ? "Checking patient folders and DICOM metadata…" : "Checking the batch before processing…"
    }

    func presentInterruption(_ notice: InterruptionNotice) {
        guard !busy, source == nil, summary == nil, errorMessage == nil else { return }
        ready = false; cleanupIncomplete = notice.ownedStaging
        publishedWithoutConfirmation = notice.publicationPossible
        presentProblem(.output, message: notice.message, url: notice.location, invalidateRecovery: false)
        problemRecords = notice.records; problemStaging = notice.stagingFolders
        interruptionMessage = "Review every location listed above before starting another batch. Recovery records are local notices; no batch data is removed automatically."
        status = problemTitle + "."
    }

    // Internal worker/directory injection keeps headless integration on the same
    // launch/event/exit path while production uses the bundled worker and records.
    func launch(arguments: [String], isScan: Bool, output: URL?,
                worker: EngineRunner = EngineRunner(), journalDirectory: URL? = InterruptionRecovery.directory) {
        beginRunState(isScan: isScan, output: output)
        runner = worker
        var workerArguments = arguments
        activeJournal = nil
        if !isScan, let directory = journalDirectory {
            let journal = directory.appendingPathComponent(UUID().uuidString + ".json")
            activeJournal = journal
            workerArguments += ["--journal", journal.path]
        }
        if !isScan { workerArguments.append("--summary") }
        worker.start(arguments: workerArguments, event: { [weak self] event in
            self?.receive(event)
        }, finished: { [weak self] code, cancelled in
            self?.finishRun(code: code, cancelled: cancelled, isScan: isScan, output: output)
        })
    }

    // Engine events and process exit are reduced in one place, including quit replies.
    func finishRun(code: Int32, cancelled: Bool, isScan: Bool, output: URL?) {
        finishingWorker = true
        defer { finishingWorker = false }
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
        lastOperationPhase = diagnosticOperationPhase
        var outcomeUncertain = false
        let elapsed = runStarted.map { Date().timeIntervalSince($0) } ?? 0
        busy = false; scanning = false; examiningInput = false; cancelling = false; runner = nil; activePatient = nil; runStarted = nil
        canForceStop = false; confirmingCancel = false
        if code == 0 && !isScan && completeReceived && errorMessage == nil && !cleanupIncomplete, let output {
            completedOutput = output
            summary = CompletionSummary(patients: completedPatients ?? includedRows.count, files: processed,
                                             excluded: excluded, output: output, elapsed: elapsed,
                                             sidecars: cleanJSONSidecars ? completedSidecars : nil,
                                             auditedSidecars: cleanJSONSidecars ? completedSidecarAudits : nil,
                                             leftOut: completedLeftOut, maskedLabels: completedMaskedLabels, missingImages: completedMissingImages,
                                             lostDiffusion: completedLostDiffusion, lostMosaics: completedLostMosaics,
                                             keptIntervals: keepIntervals, intervals: completedIntervals, lostTimeSteps: completedTimeSteps,
                                             usedProjectKey: completedWithProjectKey)
            status = idleStatus
            if InterruptionRecovery.acknowledge(activeJournal, output: output, remove: removeRecoveryRecord) == .unresolved {
                pendingAcknowledgementWarning = output
                showAcknowledgementWarning()
            }
        } else if cleanupIncomplete {
            ready = false
            status = "Incomplete output needs attention."
            if let activeJournal, let snapshot = InterruptionRecovery.snapshot(activeJournal) {
                problemRecords = [RecoveryRecordHandle(url: activeJournal, identity: snapshot.identity)]
            }
            problemStaging = problemURL.map { [$0] } ?? []
        } else if !publishedWithoutConfirmation && (engineCancelled || (!forced && cancelled && errorMessage == nil && (code == 130 || !engineResponded))) {
            // An engine that was stopped before its first message had not begun to look at the batch.
            status = "Cancelled. No completed batch was published."
            clearProblem()
            if isScan { ready = false }
            else if source != nil && !ready { status += " Check the batch again to continue." }
        } else if problem == .output, outputIssue != nil {
            // Keep an accepted preview for output replacement. The engine always
            // scans again before writing when the user retries the batch.
            ready = ready || (scanReceived && !patients.isEmpty && total > 0)
            status = problemTitle + "."
        } else if code == 0 && isScan && scanReceived && errorMessage == nil {
            ready = true
            status = readyStatus
        } else if !isScan, let output, let journal = activeJournal, errorMessage == nil || publishedWithoutConfirmation || forced {
            ready = false
            outcomeUncertain = showLeftover(journal, output: output)
        } else {
            ready = false
            status = "Batch needs attention."
            if errorMessage == nil {
                if isScan {
                    presentProblem(.processing, message: forced ? "Checking was stopped. Check the batch again."
                                   : "Folder checking stopped before it could be completed. Check the batch again.")
                } else {
                    outcomeUncertain = true
                    presentProblem(.processing, message: "The engine stopped before completion could be confirmed. Check the output location before retrying; a completed batch may already be present.", url: output)
                }
            }
        }
        if summary == nil { keptLabels = nil; summaryText = nil }
        activeOutput = nil; activeJournal = nil
        let reply = terminationReply; terminationReply = nil
        reply?(!cleanupIncomplete && !outcomeUncertain && !publishedWithoutConfirmation)
    }

    /// A run that ended without a confirmed result: says what its recovery record shows now.
    /// Returns true if it is not certain that no output is left.
    private func showLeftover(_ journal: URL, output: URL) -> Bool {
        let finalizing = processingPhase == .finalizing
        let (leftover, record) = InterruptionRecovery.leftover(journal, output: output, wroteNothing: processed == 0 && auditedFiles == 0)
        // A safe message of the engine stays unless an incomplete folder is found.
        let reported = forced ? nil : errorMessage
        status = "Batch needs attention."
        if case .staging(let folder) = leftover {
            cleanupIncomplete = true; publishedWithoutConfirmation = false
            presentProblem(.output, message: "The engine stopped before the batch was finished. It left a hidden folder with partly anonymized files: \(folder.lastPathComponent). Do not share it."
                           + (finalizing ? " A completed batch may already be present too; check the output location." : ""), url: folder)
            problemRecords = record.map { [$0] } ?? []; problemStaging = [folder]
            return true
        }
        if let reported {
            let found = FileManager.default.fileExists(atPath: output.path)
            presentProblem(.processing, message: reported, url: found ? output : output.deletingLastPathComponent())
            return true
        }
        switch leftover {
        case .output(let folder):
            publishedWithoutConfirmation = true
            presentProblem(.processing, message: "The engine stopped before completion was confirmed. The output folder of this run is there: \(folder.lastPathComponent). Review it and its anonymization report before you share it or run the batch again.", url: folder)
        case .removed, .nothingWritten:
            publishedWithoutConfirmation = false
            if let record { InterruptionRecovery.retire(record.url, identity: record.identity, remove: removeRecoveryRecord) }
            var wroteNothing = false
            if case .nothingWritten = leftover { wroteNothing = true }
            presentProblem(.processing, message: wroteNothing ? "The engine stopped before it wrote any files. No output was made. Check the batch again."
                           : "The engine stopped before the batch was finished. Its incomplete output was removed. No completed batch was published. Check the batch again.")
            return false
        case .staging, .unknown:
            presentProblem(.processing, message: "The engine stopped before completion could be confirmed, and the recovery record of this run does not show what is left. Check the output location before retrying, including hidden folders whose names begin with .dicom-batch-. A completed batch may already be present.", url: output.deletingLastPathComponent())
        }
        return true
    }

    private func cleanupLocation(_ value: Any?) -> URL? {
        guard let path = value as? String, path.hasPrefix("/"), let activeOutput else { return nil }
        let location = URL(fileURLWithPath: path, isDirectory: true).standardizedFileURL
        guard location != activeOutput.standardizedFileURL, location != source?.standardizedFileURL,
              location.deletingLastPathComponent() == activeOutput.deletingLastPathComponent().standardizedFileURL,
              location.lastPathComponent.hasPrefix(".dicom-batch-"),
              location.lastPathComponent.count > ".dicom-batch-".count else { return nil }
        return location
    }

    private var completedPatients: Int?

    // Unknown event names and unknown or malformed fields are ignored, so engine and
    // report additions do not break this version of the app.
    func receive(_ event: [String: Any]) {
        guard let name = event["event"] as? String else { return }
        engineResponded = true
        switch name {
        case "scan_progress":
            guard busy, examiningInput, !checkingSidecars, !scanReceived, !cancelling, errorMessage == nil,
                  processingPhase == .writing,
                  let files = eventCount(event["files_examined"]),
                  let folders = eventCount(event["folders_examined"]),
                  files >= scanFilesExamined, folders >= scanFoldersExamined else { return }
            scanFilesExamined = files; scanFoldersExamined = folders
            status = progressDetail
        case "sidecar_scan_progress":
            guard busy, examiningInput, cleanJSONSidecars, !scanReceived, !cancelling, errorMessage == nil,
                  let files = eventCount(event["files_examined"]),
                  let folders = eventCount(event["folders_examined"]),
                  files >= sidecarFilesExamined, folders >= sidecarFoldersExamined else { return }
            checkingSidecars = true
            sidecarFilesExamined = files; sidecarFoldersExamined = folders
            status = progressDetail
        case "scan":
            guard !cancelling, processingPhase == .writing else { return }
            resetProcessingProgress()
            examiningInput = false; checkingSidecars = false
            let checked = PatientRow.list(event["patients"]), ids = Set(checked.map(\.id))
            patients = checked + (scanning ? [] : patients.filter { leaveOut.patients.contains($0.id) && !ids.contains($0.id) })
            leftOut = LeftOut(event: event["left_out"])
            total = eventCount(event["total_files"]) ?? 0
            excluded = eventCount(event["excluded_files"]) ?? 0
            lostDiffusion = eventCount(event["diffusion_values_removed"]) ?? 0
            lostMosaics = eventCount(event["mosaics_without_count"]) ?? 0
            timeIntervals = TimeIntervals(event: event["time_intervals"])
            lostTimeSteps = eventCount(event["time_steps_removed"]) ?? 0
            let kept = Set(patients.map(\.id)).subtracting(ids)      // left out of this run, but still in the list
            recordNumbers = (((event["record_numbers"] as? [String: Any])?["patients"] as? [Any] ?? []).compactMap { $0 as? String }
                             + recordNumbers.filter { kept.contains($0) }).sorted { $0.localizedStandardCompare($1) == .orderedAscending }
            sidecarFiles = cleanJSONSidecars ? eventCount(event["sidecar_files"]) ?? 0 : 0
            completedPatients = nil
            scanReceived = true
        case "progress":
            guard !cancelling, processingPhase == .writing else { return }
            if let reported = eventCount(event["total_files"]), reported > 0 { total = reported }
            processed = min(eventCount(event["processed"]) ?? processed, max(total, processed))
            if let patient = event["patient_id"] as? String, !patient.isEmpty { activePatient = patient }
            noteStep()
            status = progressDetail
        case "sidecar_progress", "sidecar_audit_progress":
            guard busy, !scanning, !cancelling, errorMessage == nil, cleanJSONSidecars,
                  scanReceived, !examiningInput, processingPhase != .finalizing,
                  total > 0, processed >= total,
                  let count = eventCount(event[name == "sidecar_progress" ? "processed" : "audited_files"]),
                  let reportedTotal = eventCount(event["total_files"]),
                  reportedTotal == sidecarFiles, count <= sidecarFiles else { return }
            if name == "sidecar_progress" {
                guard processingPhase == .writing, sidecarPhase != .auditing,
                      count >= processedSidecars else { return }
                processedSidecars = count; sidecarPhase = .writing
            } else {
                guard processingPhase == .auditing, auditedFiles == auditTotalFiles,
                      processedSidecars == sidecarFiles, count >= auditedSidecars else { return }
                auditedSidecars = count; sidecarPhase = .auditing
            }
            activePatient = nil; noteStep(); status = progressDetail
        case "audit_progress":
            guard busy, !scanning, !cancelling, processingPhase != .finalizing, sidecarPhase != .auditing,
                  let audited = eventCount(event["audited_files"]),
                  let auditTotal = eventCount(event["total_files"]),
                  total > 0, processed >= total, auditTotal == total, audited <= auditTotal else { return }
            if processingPhase == .auditing {
                guard auditTotal == auditTotalFiles, audited >= auditedFiles else { return }
            }
            sidecarPhase = nil
            processingPhase = .auditing
            auditedFiles = audited; auditTotalFiles = auditTotal; activePatient = nil
            noteStep()
            status = progressDetail
        case "phase":
            guard busy, !scanning, !cancelling, event["name"] as? String == "finalizing",
                  processingPhase == .auditing, auditTotalFiles > 0, auditedFiles == auditTotalFiles,
                  (!cleanJSONSidecars || (processedSidecars == sidecarFiles && auditedSidecars == sidecarFiles)) else { return }
            sidecarPhase = nil
            processingPhase = .finalizing; activePatient = nil
            status = progressDetail
        case "complete":
            if cleanJSONSidecars,
               let written = eventCount(event["sidecar_files"]),
               let checked = eventCount(event["sidecar_audited_files"]),
               written == sidecarFiles, checked == written {
                completedSidecars = written; completedSidecarAudits = checked
            }
            processed = eventCount(event["processed"]) ?? (completeReceived ? processed : total)
            if let value = eventCount(event["patients"]) { completedPatients = value }
            else if !completeReceived { completedPatients = nil }
            if let value = eventCount(event["excluded_files"]) { excluded = value }
            completedLeftOut = LeftOut(event: event["left_out"]).detail
            completedMaskedLabels = eventCount(event["masked_labels"]) ?? 0
            completedMissingImages = eventCount((event["rtstruct_image_references"] as? [String: Any])?["not_in_output"]) ?? 0
            completedLostDiffusion = eventCount(event["diffusion_values_removed"]) ?? 0
            completedLostMosaics = eventCount(event["mosaics_without_count"]) ?? 0
            completedIntervals = TimeIntervals(event: event["time_intervals"])
            completedTimeSteps = eventCount(event["time_steps_removed"]) ?? 0
            completedWithProjectKey = event["project_key"] as? Bool == true
            completeReceived = true
        case "kept_labels":
            // Also while cancelling: if the output was already published, the run still completes. Otherwise finishRun drops the list.
            guard busy, !scanning, errorMessage == nil else { return }
            keptLabels = labelParts.add(event)
        case "summary":
            guard busy, !scanning, errorMessage == nil else { return }
            summaryText = (event["text"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        case "error":
            workerProtocolFailure = workerProtocolFailure || event["protocol_failure"] as? Bool == true
            outputIssue = nil
            engineCancelled = event["cancelled"] as? Bool == true
            publishedWithoutConfirmation = event["output_published"] as? Bool == true
            let message = (event["message"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "The batch could not be processed."
            if busy, !scanning, event["cleanup_failed"] as? Bool == true {
                cleanupIncomplete = true
                presentProblem(.output, message: message, url: cleanupLocation(event["staging_path"]))
            } else if busy, !scanning, !publishedWithoutConfirmation, let activeOutput,
                      let value = event["output_issue"] as? String, let issue = OutputIssue(rawValue: value) {
                outputIssue = issue
                presentProblem(.output, message: message, url: activeOutput.deletingLastPathComponent())
            } else {
                presentProblem(.processing, message: message, url: publishedWithoutConfirmation ? activeOutput : nil)
                leaveOutOffer = LeaveOutOffer(event: event["can_leave_out"])
                problemPlaces = ProblemPlace.list(event["problems"])
                problemPlacesNotListed = eventCount(event["problems_not_listed"]) ?? 0
            }
        default: break
        }
    }

    private var diagnosticOperationPhase: String {
        if scanning { return "Checking input" }
        if examiningInput { return checkingSidecars ? "Checking JSON sidecars" : "Checking input" }
        if sidecarPhase == .auditing { return "Auditing JSON sidecars" }
        if sidecarPhase == .writing { return "Writing JSON sidecars" }
        switch processingPhase {
        case .writing: return "Writing DICOM files"
        case .auditing: return "Auditing DICOM files"
        case .finalizing: return "Finalizing output"
        }
    }

    func errorDetails(version: String, build: String) -> String? {
        guard let errorMessage else { return nil }
        let phase: String
        switch problem {
        case .input: phase = "Input selection"
        case .report: phase = "Report or recovery record"
        case .output: phase = busy ? diagnosticOperationPhase : (lastOperationPhase ?? "Output location")
        case .processing: phase = busy ? diagnosticOperationPhase : (lastOperationPhase ?? "Processing")
        }
        let category = cleanupIncomplete ? "cleanup" : problem == .input ? "input" :
            problem == .report ? "report" : outputIssue.map { "output-" + $0.rawValue } ??
            (problem == .output ? "output" : workerProtocolFailure ? "worker-protocol" : "processing")
        let outcome = summary != nil && completedOutput != nil ? "Completed output confirmed" :
            publishedWithoutConfirmation && (diagnosticWorkerContext || interruptionMessage != nil) ? "Output publication uncertain" : busy ? "Operation in progress" :
            engineCancelled && diagnosticWorkerContext ? "Cancellation acknowledged" : "Completion not confirmed"
        var places = problemPlaces.map { "• \($0.text)" + ($0.kind.isEmpty ? "" : ": " + $0.kind.replacingOccurrences(of: "_", with: " ")) }
        if problemPlacesNotListed > 0 { places.append("• \(counted(problemPlacesNotListed, "more place")) not listed") }
        return ErrorDetails(version: version, build: build, phase: phase, category: category, outcome: outcome,
                            message: errorMessage + (places.isEmpty ? "" : "\n\nPlaces:\n" + places.joined(separator: "\n"))).text
    }

    func copyErrorDetails() {
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "unknown"
        guard let details = errorDetails(version: version, build: build) else { return }
        // Preserve the displayed recovery message, which can contain local paths.
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(details, forType: .string)
    }

    func revealOutput() {
        guard canInspectOutput, let output = completedOutput else { return }
        NSWorkspace.shared.activateFileViewerSelecting([output])
    }

    func openReport() {
        guard canInspectOutput, let output = completedOutput else { return }
        let report = output.appendingPathComponent("anonymization-report.json")
        var directory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: report.path, isDirectory: &directory), !directory.boolValue else {
            reportOpeningFailed(message: "The anonymization report could not be found. Check whether the output batch was moved or deleted.")
            return
        }
        if NSWorkspace.shared.open(report) { reportOpeningSucceeded() }
        else { reportOpeningFailed(message: "The report could not be opened. Reveal the output folder and try opening it there.") }
    }

    private var stepCount: (step: String, done: Int, total: Int) {
        switch sidecarPhase {
        case .writing: ("sidecars", processedSidecars, sidecarFiles)
        case .auditing: ("sidecar check", auditedSidecars, sidecarFiles)
        case nil: processingPhase == .writing ? ("files", processed, total) : ("check", auditedFiles, auditTotalFiles)
        }
    }
    func noteStep(at time: Date = Date()) {
        let count = stepCount
        if stepStart?.step != count.step { stepStart = (count.step, time, count.done) }
    }
    func remaining(at time: Date) -> String? {
        let count = stepCount
        guard progressFraction != nil, let stepStart, stepStart.step == count.step else { return nil }
        return remainingText(elapsed: time.timeIntervalSince(stepStart.time), done: count.done, start: stepStart.done, total: count.total)
    }

    private func arrangeRows() {
        accepted = Set(patients.map(\.id))
        patientRows = (patients + leftOut.folders.filter { !accepted.contains($0.id) })
            .sorted { $0.id.localizedStandardCompare($1.id) == .orderedAscending }
    }
    func includes(_ patient: String) -> Bool { accepted.contains(patient) && !leaveOut.patients.contains(patient) }
    /// False for a folder that is left out only because every file in it is, and for one that cannot be checked now.
    func canInclude(_ patient: String) -> Bool { accepted.contains(patient) || (leaveOut.patients.contains(patient) && canScan) }
    var includedRows: [PatientRow] { patientRows.filter { includes($0.id) } }

    func setIncluded(_ patient: String, _ included: Bool) {
        guard !busy, canInclude(patient) else { return }
        if included { leaveOut.patients.remove(patient) } else { leaveOut.patients.insert(patient) }
        // A run checks everything again before it writes, but a folder the last check left out has not been checked at all.
        if included && !accepted.contains(patient) { scan() } else if errorMessage == nil { status = idleStatus }
    }
    /// A choice from the error area. It takes effect with the next check.
    func setLeaveOut(_ choice: LeaveOut) {
        guard !busy else { return }
        leaveOut = choice
    }
    private var everythingChecked: Bool {
        ready && !hasBlockingProblem && patientRows.allSatisfy { accepted.contains($0.id) }
            && !appliedLeaveOut.unsupported && !appliedLeaveOut.annotated
    }
    var canIncludeAll: Bool { !busy && (everythingChecked || canScan) }
    func includeAll() {
        guard canIncludeAll else { return }
        let checked = everythingChecked
        leaveOut = LeaveOut()
        if !checked { scan() } else { status = idleStatus }
    }
    /// What is left out now, with the counts of the last check or run if it had the same choices.
    var leftOutDetail: String? {
        guard !patientRows.isEmpty else { return leaveOut.detail }
        var current = leaveOut == appliedLeaveOut ? leftOut : LeftOut()
        current.folderCount = patientRows.count - includedRows.count
        return current.detail(choice: leaveOut)
    }
    var lostDiffusionNote: String? { leaveOut == appliedLeaveOut ? diffusionNote(lostDiffusion) : nil }
    var lostMosaicNote: String? { leaveOut == appliedLeaveOut ? mosaicNote(lostMosaics) : nil }
    var lostTimeStepsNote: String? { leaveOut == appliedLeaveOut ? timeStepsNote(lostTimeSteps, past: false, keptIntervals: keepIntervals) : nil }
    var intervalNotes: [String] { leaveOut == appliedLeaveOut ? timeIntervals?.notes(past: false) ?? [] : [] }
    /// What the checked batch will lose or show, said before the run.
    var previewWarnings: [String] {
        [lostDiffusionNote, lostTimeStepsNote, lostMosaicNote, recordNumberNote(includedRecordNumbers)].compactMap { $0 } + intervalNotes
    }
    /// Whenever a run can be started with it, the effect of keeping time intervals is in view.
    var showsIntervalWarning: Bool { keepIntervals && (!busy || scanning) }
    var rawDataDetail: String? { leaveOut == appliedLeaveOut ? leftOut.rawDataDetail : nil }

    /// The place itself if its path is known, or else the patient folder; never anything outside the batch.
    func location(of place: ProblemPlace) -> URL? {
        guard let source else { return nil }
        let parts = (place.path ?? place.patient).split(separator: "/", omittingEmptySubsequences: false).map(String.init)
        guard !parts.contains(where: { ["", ".", ".."].contains($0) }) else { return nil }
        var url = parts.reduce(source) { $0.appendingPathComponent($1) }
        for _ in parts where !FileManager.default.fileExists(atPath: url.path) { url.deleteLastPathComponent() }
        return url
    }
    func showInFinder(_ place: ProblemPlace) {
        guard let url = location(of: place) else { return }
        NSWorkspace.shared.activateFileViewerSelecting([url])
    }

    var recordNumberList: String { includedRecordNumbers.joined(separator: "\n") }
    func copyRecordNumbers() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(recordNumberList, forType: .string)
    }
    /// The preview lists the folders whose number their files record first, so that they can be found.
    var previewRows: [PatientRow] {
        let recorded = Set(recordNumbers)
        return patientRows.filter { recorded.contains($0.id) } + patientRows.filter { !recorded.contains($0.id) }
    }
    func isRecordNumber(_ patient: String) -> Bool { recordNumbers.contains(patient) }

    func chooseSummaryFile() {
        guard !busy, openPanel == nil, summaryText != nil else { return }
        let panel = NSSavePanel()
        panel.title = "Save the summary"
        panel.message = "Counts and rules only. No file names or patient numbers."
        panel.nameFieldStringValue = "batch-summary.txt"
        panel.prompt = "Save Summary"
        present(panel) { self.saveSummary(to: $0) }
    }
    /// Never into the batch folder or the output folder.
    func saveSummary(to url: URL) {
        guard !busy, let summaryText else { return }
        selectionNote = nil
        if [source, completedOutput].contains(where: { $0.map { isInside(url, $0) } ?? false }) { refusingSummaryPlace = true; return }
        do { try Data(summaryText.utf8).write(to: url, options: .atomic) }
        catch { selectionNote = "The file could not be saved. Choose another location." }
    }

    func copyLabels() {
        guard let keptLabels else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(keptLabels.table, forType: .string)
    }

    /// After an output problem: check again with the same output location.
    var canRetryOutput: Bool {
        !busy && source != nil && errorMessage != nil && problem == .output && !cleanupIncomplete && interruptionMessage == nil
    }
    func retryOutput() {
        guard canRetryOutput else { return }
        if let outputParent, !validateOutput(outputParent) { return }
        clearProblem(); ready = false; status = idleStatus
        scan()
    }

    /// The folder that a warning is about, if it is there.
    var canShowProblemFolder: Bool {
        guard errorMessage != nil, let problemURL, cleanupIncomplete || interruptionMessage != nil || publishedWithoutConfirmation else { return false }
        return FileManager.default.fileExists(atPath: problemURL.path)
    }
    func showProblemFolder() {
        guard canShowProblemFolder, let problemURL else { return }
        NSWorkspace.shared.activateFileViewerSelecting([problemURL])
    }

    var canDismissNotice: Bool { !busy && errorMessage != nil && problem == .output && (cleanupIncomplete || interruptionMessage != nil) }
    func requestDismissNotice() {
        guard canDismissNotice else { return }
        confirmingDismiss = true
    }
    var dismissQuestion: String {
        let left = problemStaging.filter { FileManager.default.fileExists(atPath: $0.path) }
        var text = "Dismissing removes only this app's record. No output folder and no incomplete folder is removed."
        if !left.isEmpty {
            text = "\(left.count == 1 ? "The incomplete folder still exists" : "These incomplete folders still exist"): \(left.map(\.path).joined(separator: ", ")). " + text
        } else if cleanupIncomplete && problemStaging.isEmpty {
            text = "An incomplete folder may still be in the output location. " + text
        }
        if problemRecords.isEmpty { text += " A record that cannot be read is kept, so this notice can appear again." }
        return text
    }
    /// Removes only the local records, each only if it is still the one that was shown and no process owns it.
    func dismissNotice() {
        confirmingDismiss = false
        guard canDismissNotice else { return }
        var kept = false
        for record in problemRecords {
            var value = stat()
            if lstat(record.url.path, &value) != 0 && errno == ENOENT { continue }
            let owner = InterruptionRecovery.snapshot(record.url)?.entry["pid"] as? Int
            if let owner, owner > 0, owner <= Int(Int32.max), kill(pid_t(owner), 0) == 0 || errno == EPERM { kept = true; continue }
            if !InterruptionRecovery.retire(record.url, identity: record.identity, remove: removeRecoveryRecord) { kept = true }
        }
        if kept {
            selectionNote = "A recovery record changed or could not be removed, so it was kept."
            return
        }
        let directory = problemRecords.first?.url.deletingLastPathComponent()
        clearProblem(); publishedWithoutConfirmation = false; selectionNote = nil; status = idleStatus
        if outputDerived, let source { outputParent = source.deletingLastPathComponent() }
        // Records that the notice did not show are shown next.
        if source == nil, let directory { refreshInterruptionRecords(in: directory) }
    }

    var hasBlockingProblem: Bool { errorMessage != nil && problem != .report }
    var canAnonymize: Bool {
        ready && !busy && outputParent != nil && !hasBlockingProblem && (patientRows.isEmpty || patientRows.contains { includes($0.id) })
    }
    var canScan: Bool { source != nil && !busy && (errorMessage == nil || problem == .processing) }
    var canInspectOutput: Bool { completedOutput != nil && !busy }
    /// A run needs the room for its progress and its summary; otherwise the smallest window would cut off the buttons.
    var showsExplanations: Bool { summary == nil && (!busy || scanning) && !needsRoomForWarnings }
    /// With a warning about the checked batch, the standing explanations make room for it.
    var needsRoomForWarnings: Bool {
        summary == nil && errorMessage == nil && (keepIntervals || !previewWarnings.isEmpty)
    }

    var problemTitle: String {
        switch problem {
        case .input: return "Choose a batch folder"
        case .output:
            if cleanupIncomplete { return "Incomplete output needs attention" }
            if interruptionMessage != nil { return "Previous batch needs review" }
            switch outputIssue {
            case .space: return "Not enough disk space"
            case .permissions: return "Output location is not writable"
            case .conflict: return "Choose another output location"
            default: return "Output location unavailable"
            }
        case .processing: return "Batch needs attention"
        case .report: return acknowledgementWarning ? "Batch completed; recovery record needs attention" : "Report unavailable"
        }
    }
    var recoveryMessage: String {
        if let interruptionMessage { return interruptionMessage }
        switch problem {
        case .input: return "Choose the parent folder containing numerical patient subfolders, such as 00001."
        case .output:
            if cleanupIncomplete {
                return problemURL == nil
                    ? "Reconnect the output volume and inspect it for incomplete staging from this run. Its folder could not be identified safely here. Then dismiss this warning and check the batch again. Source files were not changed."
                    : "Remove only the incomplete staging folder shown here (the Finder shows hidden folders with Command-Shift-Period). Reconnect the output volume if needed. Then dismiss this warning and check the batch again. Source files were not changed."
            }
            switch outputIssue {
            case .space:
                return "Free space at this location or choose another output folder, then try again. The space estimate is approximate; available space can change while processing."
            case .permissions:
                return "Choose a writable output folder, or restore write access to this location, then try again."
            case .conflict:
                return "Choose an output location and try again. Each run creates a new batch folder; existing output is never overwritten."
            case .unknown:
                return "Check the output volume and choose another writable location, then try again."
            default:
                return "Reconnect the output volume or choose another existing folder, then try again."
            }
        case .processing:
            return leaveOutOffer == nil ? "Correct the reported problem, then check again. You can change the batch folder or output location."
                : "Correct the reported problem, or choose below what to leave out. Then check again."
        case .report:
            if acknowledgementWarning { return "Reveal the completed output to review it, or dismiss this local-record warning. Dismissing keeps the completed result and does not remove the unresolved recovery record." }
            return "Reveal the output location to look for the report, or dismiss this message. The completed-batch record is kept."
        }
    }
    var recoveryTitle: String {
        switch problem {
        case .input: "Choose Folder…"
        case .output: "Choose Location…"
        case .processing: source == nil ? "Choose Folder…" : leaveOut != appliedLeaveOut ? "Leave Out and Check Again" : "Check Again"
        case .report: "Reveal Output"
        }
    }
    func recover() {
        guard !busy else { return }
        switch problem {
        case .input: chooseSource()
        case .output: chooseOutput()
        case .processing: if source == nil { chooseSource() } else { scan() }
        case .report: revealOutput()
        }
    }
    private var idleStatus: String {
        if let summary {
            return "Complete · \(counted(summary.files, "DICOM file")) across \(counted(summary.patients, "patient")) in \(elapsedText(summary.elapsed))." + (summary.sidecarDetail.map { " " + $0 + "." } ?? "")
        }
        if ready { return readyStatus }
        return source == nil ? "Choose a batch folder to begin." : "Check the batch again to continue."
    }
    private var readyStatus: String {
        let rows = includedRows
        if rows.isEmpty && !patientRows.isEmpty { return "Choose at least one patient folder." }
        return "Ready · \(counted(rows.count, "patient")) and \(counted(rows.reduce(0) { $0 + $1.files }, "DICOM file"))."
    }
    private func clearProblem(invalidateRecovery: Bool = true) {
        lastOperationPhase = nil
        workerProtocolFailure = false
        diagnosticWorkerContext = false
        if invalidateRecovery { recoveryGeneration = UUID() }
        acknowledgementWarning = false
        lastInspectedNotice = nil
        interruptionMessage = nil
        errorMessage = nil; problemURL = nil; problem = .processing; cleanupIncomplete = false; outputIssue = nil
        problemRecords = []; problemStaging = []; confirmingDismiss = false
        clearProblemPlaces()
    }
    private func clearProblemPlaces() {
        leaveOutOffer = nil; problemPlaces = []; problemPlacesNotListed = 0
    }
    private func presentProblem(_ kind: BatchProblem, message: String, url: URL? = nil,
                                invalidateRecovery: Bool = true) {
        if !busy && !finishingWorker {
            lastOperationPhase = nil
            workerProtocolFailure = false
            diagnosticWorkerContext = false
        } else {
            diagnosticWorkerContext = true
        }
        if invalidateRecovery { recoveryGeneration = UUID() }
        acknowledgementWarning = false
        lastInspectedNotice = nil
        interruptionMessage = nil
        clearProblemPlaces()
        problemRecords = []; problemStaging = []; confirmingDismiss = false
        problem = kind; problemURL = url; errorMessage = message
        if kind == .processing { ready = false }
        if kind != .report { status = problemTitle + "." }
    }
    private func rejectSource(_ url: URL?, message: String) {
        // A present batch, its result and an open message stay as they are.
        if source != nil || (errorMessage != nil && problem != .input) {
            selectionNote = String(message.prefix { $0 != "." }) + ". Nothing was changed."
            return
        }
        forgetCheck(); leaveOut = LeaveOut()
        presentProblem(.input, message: message, url: url)
    }
    private func showAcknowledgementWarning() {
        guard let output = pendingAcknowledgementWarning, output == completedOutput, summary != nil else { return }
        presentProblem(.report,
            message: "The batch completed, but its local recovery record could not be acknowledged safely. Your completed result is retained. A recovery notice may appear next time; review this output before retrying to avoid a duplicate batch. No batch data was deleted.", url: output)
        acknowledgementWarning = true
    }

    // Pure report-result reduction is shared by native opening and headless checks.
    func reportOpeningFailed(message: String) {
        guard canInspectOutput, let output = completedOutput else { return }
        presentProblem(.report, message: message, url: output)
    }
    func reportOpeningSucceeded() {
        guard !busy, problem == .report else { return }
        clearProblem(); showAcknowledgementWarning(); status = idleStatus
    }
    func dismissReportProblem() {
        guard !busy, problem == .report else { return }
        if acknowledgementWarning { pendingAcknowledgementWarning = nil }
        clearProblem(); showAcknowledgementWarning(); status = idleStatus
    }

    func resetProcessingProgress() {
        processingPhase = .writing; auditedFiles = 0; auditTotalFiles = 0
        processedSidecars = 0; auditedSidecars = 0; sidecarPhase = nil; activePatient = nil; stepStart = nil
    }

    var isFinalizing: Bool {
        sidecarPhase == nil && !examiningInput && !(cleanJSONSidecars && sidecarFiles > 0 && processingPhase == .writing) && (processingPhase == .finalizing || (processingPhase == .writing && total > 0 && processed >= total))
    }
    var progressFraction: Double? {
        guard !cancelling, !examiningInput, !isFinalizing else { return nil }
        if sidecarPhase == .writing { return sidecarFiles > 0 ? Double(processedSidecars) / Double(sidecarFiles) : nil }
        if sidecarPhase == .auditing { return sidecarFiles > 0 ? Double(auditedSidecars) / Double(sidecarFiles) : nil }
        if cleanJSONSidecars && sidecarFiles > 0 && processingPhase == .writing && processed >= total { return nil }
        if processingPhase == .auditing {
            return auditTotalFiles > 0 ? Double(auditedFiles) / Double(auditTotalFiles) : nil
        }
        return processed > 0 && total > 0 ? Double(processed) / Double(total) : nil
    }
    var progressTitle: String {
        if cancelling { return "Cancelling" }
        if examiningInput && checkingSidecars { return "Checking JSON sidecars" }
        if examiningInput { return "Checking batch" }
        if sidecarPhase == .writing { return "Cleaning JSON sidecars" }
        if sidecarPhase == .auditing { return "Checking JSON sidecars" }
        if processingPhase == .auditing { return "Checking output" }
        return isFinalizing ? "Finalizing batch" : processed == 0 ? "Preparing batch" : "Anonymizing"
    }
    var progressDetail: String {
        if cancelling { return "Waiting for the engine to stop or finish publication…" }
        if sidecarPhase == .writing { return "\(processedSidecars.formatted()) of \(sidecarFiles.formatted()) JSON sidecars cleaned" }
        if sidecarPhase == .auditing { return "\(auditedSidecars.formatted()) of \(sidecarFiles.formatted()) JSON sidecars checked" }
        if examiningInput && checkingSidecars { return "\(counted(sidecarFilesExamined, "JSON file")) · \(counted(sidecarFoldersExamined, "folder")) examined" }
        if examiningInput { return "\(counted(scanFilesExamined, "file")) · \(counted(scanFoldersExamined, "folder")) examined" }
        if processingPhase == .auditing { return "\(auditedFiles.formatted()) of \(auditTotalFiles.formatted()) files checked" }
        if processingPhase == .finalizing { return "Checks passed. Preparing the report and publishing the batch…" }
        return isFinalizing ? "Writing is complete. Checking output and preparing the report…" :
            processed == 0 ? "Checking the batch before writing files…" :
            "Anonymizing patient \(activePatient ?? "—") · \(processed.formatted()) of \(total.formatted()) files"
    }

    /// The Cancel button and Esc. A run that writes output asks first; a check stops at once.
    func requestCancel() {
        if quitNeedsConfirmation { confirmingCancel = true } else { cancel() }
    }
    var cancelQuestion: String {
        processingPhase == .finalizing ? "The batch is being finished and may still be published. Your original files stay as they are."
            : "If you stop now, nothing is published. Your original files stay as they are."
    }

    func cancel() {
        confirmingCancel = false
        guard busy, !cancelling else { return }
        cancelling = true; status = "Cancellation requested. Waiting for the engine…"; runner?.cancel()
        let run = runNumber
        DispatchQueue.main.asyncAfter(deadline: .now() + forceStopDelay) { [weak self] in
            guard let self, self.runNumber == run, self.busy, self.cancelling else { return }
            self.canForceStop = true
        }
    }

    var forceStopExplanation: String {
        processingPhase == .finalizing
            ? "The engine has not stopped. It may still be publishing the batch; after Force Stop, check the output location."
            : scanning ? "The engine has not stopped. Force Stop ends it at once."
            : "The engine has not stopped. Force Stop ends it at once and may leave an incomplete hidden folder."
    }
    func forceStop() {
        guard busy, canForceStop else { return }
        canForceStop = false; forced = true
        status = "Stopping the engine…"; runner?.forceStop()
    }

    /// Checking a batch can be repeated in no time. Processing it cannot, and an early end leaves no output.
    var quitNeedsConfirmation: Bool { busy && !scanning && !cancelling }

    func prepareToQuit(completion: @escaping (Bool) -> Void) {
        terminationReply = completion
        cancel()
    }

    func acceptDrop(_ providers: [NSItemProvider]) -> Bool {
        guard !busy else { return false }
        if providers.count > 1 { rejectSource(nil, message: "Drop one folder: the one that contains the patient folders.") }
        guard providers.count == 1, let provider = providers.first else { return false }
        _ = provider.loadObject(ofClass: URL.self) { [weak self] url, _ in
            Task { @MainActor in
                if let url { self?.selectSource(url) }
                else if let self, !self.busy { self.rejectSource(nil, message: "The dropped folder could not be read. Use Choose Folder.") }
            }
        }
        return true
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var model: BatchModel?
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { model?.busy != true }
    /// Says what the Cancel question says at this moment: in the last step the batch may still be published.
    func quitAlert(_ model: BatchModel) -> NSAlert {
        let alert = NSAlert()
        alert.messageText = "The batch is not finished. Stop it and quit?"
        alert.informativeText = model.cancelQuestion
        alert.addButton(withTitle: "Continue Processing")
        alert.addButton(withTitle: "Stop and Quit")
        return alert
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let model, model.busy else { return .terminateNow }
        if model.quitNeedsConfirmation {
            let alert = quitAlert(model)
            guard alert.runModal() == .alertSecondButtonReturn else { return .terminateCancel }
            guard model.busy else { return .terminateNow }      // it finished in the meantime
        }
        model.prepareToQuit { mayQuit in sender.reply(toApplicationShouldTerminate: mayQuit) }
        return .terminateLater
    }
}

#if !MODEL_TEST
@main
struct DICOMAnonymizerApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var model = BatchModel()
    @AppStorage("UIAppearance") private var appearance = "system"
    init() {
        let store = LumenThemeStore(registry: DICOMTheme.registry,
            configuration: LumenStoreConfiguration(appName: "DICOMAnonymizer"))
        LumenThemeStore.install(store, watchesThemesFolder: false)
    }
    var body: some Scene {
        Window("DICOM Anonymizer 2.1", id: "batch") {
            BatchView(model: model).lumenPaletteRoot(windowChrome: false)
                .preferredColorScheme(appearance == "light" ? .light : appearance == "dark" ? .dark : nil)
                .onAppear { delegate.model = model }
                // The close button is off while a batch is checked or processed.
                .windowDismissBehavior(model.busy ? .disabled : .automatic)
        }
        .defaultSize(width: 820, height: 840)
        .windowResizability(.contentMinSize)
        .commands {
            CommandGroup(after: .toolbar) {
                Picker("Appearance", selection: $appearance) {
                    Text("System").tag("system")
                    Text("Light").tag("light")
                    Text("Dark").tag("dark")
                }
            }
            CommandGroup(replacing: .newItem) {
                Button("Open Batch Folder…", action: model.chooseSource).keyboardShortcut("o").disabled(model.busy)
                Button("Choose Output Location…", action: model.chooseOutput)
                    .keyboardShortcut("o", modifiers: [.command, .shift]).disabled(model.busy)
                Button("Check Again", action: model.scan)
                    .keyboardShortcut("r").disabled(!model.canScan)
                Button("Anonymize Batch", action: model.anonymize)
                    .keyboardShortcut(.return, modifiers: .command).disabled(!model.canAnonymize)
                Divider()
                Button("Reveal Output in Finder", action: model.revealOutput)
                    .keyboardShortcut("r", modifiers: [.command, .shift])
                    .disabled(!model.canInspectOutput)
                Button("Open Report", action: model.openReport)
                    .keyboardShortcut("r", modifiers: [.command, .option])
                    .disabled(!model.canInspectOutput)
            }
        }
    }
}
#endif
