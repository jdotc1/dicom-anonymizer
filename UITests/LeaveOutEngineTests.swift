import Foundation

// The app's model with the real engine on an invented batch: a stopped check, choices, a run and the label list.
// Needs DICOM_TEST_PYTHON (with pydicom), DICOM_TEST_REPOSITORY and DICOM_TEST_TMPDIR. Shows no window.
@main struct LeaveOutEngineTests {
    struct Failure: Error { let message: String }

    @MainActor static func main() async {
        do { try await check() } catch { print("FAIL: \(error)"); exit(1) }
    }
    @MainActor static func check() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let python = env["DICOM_TEST_PYTHON"], let repository = env["DICOM_TEST_REPOSITORY"], let base = env["DICOM_TEST_TMPDIR"] else { throw Failure(message: "environment") }
        let root = URL(fileURLWithPath: base).appendingPathComponent(UUID().uuidString), suite = NSTemporaryDirectory() + "LeaveOutEngine." + UUID().uuidString
        guard let defaults = UserDefaults(suiteName: suite) else { throw Failure(message: "preferences") }
        defer { defaults.removePersistentDomain(forName: suite); try? FileManager.default.removeItem(at: root) }
        let source = root.appendingPathComponent("batch"), output = root.appendingPathComponent("output")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let fixture = try Process.run(URL(fileURLWithPath: python), arguments: ["-B", repository + "/UITests/Fixtures/leave_out_batch.py", source.path])
        fixture.waitUntilExit()

        func require(_ value: Bool, _ message: String) throws { if !value { throw Failure(message: message) } }
        func require<Value>(value: Value?) throws -> Value { if let value { return value }; throw Failure(message: "fixture") }
        let model = BatchModel(defaults: defaults)
        model.source = source; model.outputParent = root
        func work(_ destination: URL?) async throws {
            let worker = EngineRunner(command: { (URL(fileURLWithPath: python), ["-I", "-B", "-u", repository + "/bootstrap.py"] + $0) })
            model.launch(arguments: model.engineArguments(source: source, output: destination), isScan: destination == nil, output: destination,
                         worker: worker, journalDirectory: root.appendingPathComponent("records"))
            let deadline = Date().addingTimeInterval(60)
            while model.busy && Date() < deadline { try await Task.sleep(for: .milliseconds(5)) }
            if model.busy { worker.cancel(); throw Failure(message: "the engine did not finish") }
        }

        try await work(nil)
        try require(model.leaveOutOffer == LeaveOutOffer(unsupported: 1, annotated: 0, patients: ["00002"], patientsLeft: 2), "offer: \(String(describing: model.leaveOutOffer)) \(model.errorMessage ?? "")")
        try require(Set(model.problemPlaces.compactMap { model.location(of: $0)?.path }) == [source.path + "/00001/pet.dcm", source.path + "/00002/mr.dcm"], "places: \(model.problemPlaces)")
        try require(!model.canAnonymize && model.canScan, "a stopped batch can only be checked again")
        print("PASS a stopped check offers what helps and says where the files are")

        model.setLeaveOut(LeaveOut(unsupported: true, patients: ["00002"]))
        try await work(nil)
        try require(model.errorMessage == nil && model.canAnonymize && model.status == "Ready · 2 patients and 6 DICOM files.", model.errorMessage ?? model.status)
        try require(model.patientRows.map(\.id) == ["00001", "00002", "00003"] && model.includedRows.map(\.id) == ["00001", "00003"], "rows: \(model.patientRows)")
        try require(model.leftOutDetail == "1 patient folder and 1 file of an unsupported type", model.leftOutDetail ?? "nothing left out")
        print("PASS the choices let the rest go on")

        // A file of 00001 also lies in 00004. Leaving out one of the two folders is not enough.
        let chosen = LeaveOut(unsupported: true, patients: ["00002"]), stray = source.appendingPathComponent("00004")
        try FileManager.default.createDirectory(at: stray, withIntermediateDirectories: true)
        let file = try require(value: FileManager.default.contentsOfDirectory(at: source.appendingPathComponent("00001"), includingPropertiesForKeys: nil)
            .filter { $0.lastPathComponent != "pet.dcm" && $0.pathExtension == "dcm" }.min { $0.path < $1.path })
        try FileManager.default.copyItem(at: file, to: stray.appendingPathComponent("copy.dcm"))
        try await work(nil)
        try require(model.leaveOutOffer == LeaveOutOffer(patients: ["00001", "00004"], patientsLeft: 1), "offer: \(String(describing: model.leaveOutOffer)) \(model.errorMessage ?? "")")
        model.setLeaveOut(LeaveOut(unsupported: true, patients: ["00002", "00004"]))
        try await work(nil)
        try require(model.leaveOutOffer == LeaveOutOffer(patients: ["00001"], patientsLeft: 1) && !model.canAnonymize, "one folder is enough: \(model.errorMessage ?? model.status)")
        model.setLeaveOut(LeaveOut(unsupported: true, patients: ["00001", "00002", "00004"]))
        try await work(nil)
        try require(model.errorMessage == nil && model.canAnonymize && model.includedRows.map(\.id) == ["00003"], model.errorMessage ?? model.status)
        print("PASS a conflict goes only with all its folders")

        try FileManager.default.removeItem(at: stray)
        model.setLeaveOut(chosen)
        try await work(nil)

        try await work(output)
        let summary = model.summary
        try require(model.errorMessage == nil && summary?.patients == 2 && summary?.files == 6 && model.completedOutput == output, model.errorMessage ?? "\(String(describing: summary))")
        try require(summary?.leftOut == "1 patient folder and 1 file of an unsupported type" && summary?.maskedLabels == 1 && summary?.missingImages == 0, "\(String(describing: summary))")
        try require(Set(try FileManager.default.contentsOfDirectory(atPath: output.path)) == ["00001", "00003", "anonymization-report.json"], "folders of the output")
        let kept = model.keptLabels
        try require(kept?.complete == true && kept?.labels.contains { $0.attribute == "SeriesDescription" && $0.text == "Planning CT X" && $0.files == 1 && $0.patients == 1 } == true, "labels: \(String(describing: kept))")
        try require(kept?.labels.contains { $0.text.contains("Placeholder") } == false, "a name of the patient is in the list")
        print("PASS a run writes the chosen patients and lists the labels")
    }
}
