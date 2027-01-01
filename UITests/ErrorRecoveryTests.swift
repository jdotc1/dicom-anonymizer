import SwiftUI
import LumenUI
import AppKit

@main struct ErrorRecoveryTests {
    @MainActor static func main() {
        _ = NSApplication.shared
        do {
            if CommandLine.arguments.contains("--busy-only") {
                try RecoveryChecks.cancellationAndBusyActionsStayConsistent()
                print("PASS: busy actions with an existing completed-output record; no engine processing")
                return
            }
            try RecoveryChecks.rejectedSourceCannotRunPreviousBatch()
            try RecoveryChecks.outputRecoveryPreservesReadyBatchAndPreferences()
            try RecoveryChecks.missingReportPreservesCompletion()
            try RecoveryChecks.cancellationAndBusyActionsStayConsistent()
            print("PASS: four focused recovery model checks; no engine processing")
            let f = try RecoveryFixture(); defer { f.cleanup() }
            let model = f.model
            let long = URL(fileURLWithPath: "/Synthetic/" + String(repeating: "Long folder name ", count: 12))
            model.source = long; model.outputParent = long; model.completedOutput = long
            model.summary = CompletionSummary(patients: 1, files: 3, excluded: 0, output: long, elapsed: 2)
            // Both options of the card on, so that it is at its tallest. A summary is there, so that no check starts.
            model.setKeepIntervals(true); model.useProjectKey(long)
            try RecoveryChecks.require(!model.busy && model.showsIntervalWarning && model.projectKey != nil, "Both options must be on")
            for kind in [BatchProblem.input, .output, .processing, .report] {
                model.problem = kind; model.problemURL = long
                model.errorMessage = "The requested operation could not be completed."
                for scheme in [ColorScheme.light, .dark] {
                    let host = NSHostingController(rootView: BatchView(model: model).content.lumenPaletteRoot(windowChrome: false).environment(\.colorScheme, scheme))
                    // The view stretches with the window, so ask what it needs at least.
                    let size = host.sizeThatFits(in: CGSize(width: BatchView.smallest.width, height: 100))
                    FileHandle.standardError.write(Data("\(kind) \(scheme): \(size)\n".utf8))
                    try RecoveryChecks.require(size.width <= BatchView.smallest.width && size.height <= BatchView.smallest.height, "Recovery layout must fit the smallest window")
                }
            }
            print("PASS: public recovery layouts in light/dark")
        } catch {
            FileHandle.standardError.write(Data("FAIL: \(error)\n".utf8)); exit(1)
        }
    }
}
