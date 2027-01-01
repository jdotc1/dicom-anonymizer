import SwiftUI
import AppKit
import LumenTokens
import LumenUI

private extension View {
    /// The one surface for grouped content.
    func card(_ palette: LumenResolvedPalette, fill: LumenToken = .bgElevated) -> some View {
        background(palette[fill], in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(palette[.borderSubtle]))
    }
}

struct BatchHeader: View {
    @Environment(\.lumenPalette) private var palette
    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            LumenSymbol("lumen.anonymize", size: 18).foregroundStyle(palette[.accent]).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text("DICOM Anonymizer 2.1").bold()
                Text("Anonymize a whole batch while keeping every patient identifier aligned.").foregroundStyle(palette[.fgSecondary])
            }
            Spacer(minLength: 0)
        }
    }
}

final class DropState: ObservableObject {
    @Published var targeted = false
}

struct FolderInput: View {
    @Environment(\.lumenPalette) private var palette
    let source: URL?
    let busy: Bool
    let choose: () -> Void
    let acceptDrop: ([NSItemProvider]) -> Bool
    @StateObject private var drop = DropState()
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            LumenDropZone(source?.lastPathComponent ?? "Drop a batch folder", isTargeted: drop.targeted)
                .frame(height: 84)
                .help(source?.path ?? "Choose the batch folder containing numerical patient folders.")
            HStack {
                Text("Each immediate patient folder must have a numerical name, such as 00001.")
                    .foregroundStyle(palette[.fgSecondary])
                Spacer()
                Button(source == nil ? "Choose Folder…" : "Change Folder…", action: choose).disabled(busy)
                    .help("Choose a batch folder. Command-O.")
            }
        }
        .onDrop(of: [.fileURL], isTargeted: $drop.targeted, perform: acceptDrop)
        .accessibilityIdentifier("batchDropZone")
    }
}

struct PatientPreview: View {
    @Environment(\.lumenPalette) private var palette
    @ObservedObject var model: BatchModel
    var body: some View {
        let rows = model.patientRows, included = model.includedRows
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text("Patients").bold()
                Spacer()
                if !rows.isEmpty {
                    Text((included.count == rows.count ? "" : "\(included.count) of ") + counted(rows.count, "patient") + " · "
                         + counted(included.reduce(0) { $0 + $1.files }, "DICOM file")).foregroundStyle(palette[.fgSecondary])
                }
            }
            if !rows.isEmpty {
                HStack {
                    Text("Folder / PatientName / PatientID").frame(maxWidth: .infinity, alignment: .leading)
                    Text("Series").frame(width: 65, alignment: .trailing)
                    Text("Files").frame(width: 70, alignment: .trailing)
                }.foregroundStyle(palette[.fgSecondary])
            }
            Rectangle().fill(palette[.borderSubtle]).frame(height: 1)
            ScrollView {
                LazyVStack(spacing: 9) {
                    ForEach(model.previewRows) { row($0) }
                    if rows.isEmpty { Text("Patient identifiers will appear after the folder is checked.").foregroundStyle(palette[.fgSecondary]).padding(.vertical, 12) }
                }
            }.frame(minHeight: 40, maxHeight: .infinity).layoutPriority(-1)       // the list scrolls before the notes do
            if let detail = model.leftOutDetail { LeftOutLine(text: "Left out: \(detail).", model: model) }
            // In one place that scrolls if the smallest window has no room for all of it.
            if model.summary == nil, model.rawDataDetail != nil || model.excluded > 0 || !model.previewWarnings.isEmpty {
                ScrollingWhenTight(spacing: 9) {
                    if let detail = model.rawDataDetail { Text("\(detail), always left out.").foregroundStyle(palette[.fgSecondary]) }
                    ForEach(model.previewWarnings, id: \.self) { warning in
                        HStack(alignment: .firstTextBaseline) {
                            Label(warning, systemImage: "exclamationmark.triangle").fixedSize(horizontal: false, vertical: true)
                            // Beside the note, which names only four of the folders.
                            if warning == recordNumberNote(model.includedRecordNumbers) {
                                Spacer(minLength: 0)
                                Button("Copy Numbers", action: model.copyRecordNumbers).controlSize(.small).fixedSize()
                                    .help("Copy the numbers of all these folders, one on each line.")
                            }
                        }
                    }
                    if model.excluded > 0 { Text("\(counted(model.excluded, "non-DICOM or system file")) excluded from output.").foregroundStyle(palette[.fgSecondary]) }
                }
            }
        }
        .padding(12).card(palette)
    }

    private func row(_ patient: PatientRow) -> some View {
        let included = model.includes(patient.id)
        let state = included ? (model.activePatient == patient.id ? "Processing" : "") : "Left out"
        return HStack {
            Toggle(isOn: Binding(get: { included }, set: { model.setIncluded(patient.id, $0) })) {
                Text(patient.id).monospaced().bold().lineLimit(1).truncationMode(.middle)
            }
            .toggleStyle(.lumenCheckbox).disabled(model.busy || !model.canInclude(patient.id))
            .help(model.canInclude(patient.id) ? patient.id : "Every file in this folder is left out. Choose Include All Again to check it.")
            .frame(maxWidth: .infinity, alignment: .leading)
            if model.isRecordNumber(patient.id) { Text("Number recorded in files").lineLimit(1).fixedSize() }
            if included { Text(state).foregroundStyle(palette[.accent]) } else { Text(state) }
            Text(patient.series > 0 ? "\(patient.series)" : "–").frame(width: 65, alignment: .trailing)
            Text("\(patient.files)").frame(width: 70, alignment: .trailing)
        }
        .foregroundStyle(palette[included ? .fgPrimary : .fgSecondary])
        .accessibilityElement(children: .combine)
    }
}

/// Notes that scroll if the smallest window has no room for all of them.
struct ScrollingWhenTight<Content: View>: View {
    let spacing: CGFloat
    @ViewBuilder let content: () -> Content
    var body: some View {
        ViewThatFits(in: .vertical) {
            notes
            ScrollView { notes }.scrollIndicators(.visible).frame(minHeight: 40)
        }
    }
    private var notes: some View {
        VStack(alignment: .leading, spacing: spacing, content: content).frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct LeftOutLine: View {
    @Environment(\.lumenPalette) private var palette
    let text: String
    @ObservedObject var model: BatchModel
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(text).foregroundStyle(palette[.fgSecondary]).lineLimit(2).fixedSize(horizontal: false, vertical: true)
            Spacer()
            Button("Include All Again", action: model.includeAll).disabled(!model.canIncludeAll)
                .help("Leave nothing out. The batch is checked again if necessary.")
        }
    }
}

struct OutputSection: View {
    @Environment(\.lumenPalette) private var palette
    let parent: URL?
    var unavailable: String? = nil
    let disabled: Bool
    let explained: Bool
    let choose: () -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                VStack(alignment: .leading, spacing: 5) {
                    Text("Save anonymized batch in").bold()
                    Text(parent?.path ?? unavailable.map { "Last used location is not available: \($0)" } ?? "Choose an output location")
                        .id(parent).lineLimit(2).truncationMode(.middle).textSelection(.enabled).foregroundStyle(palette[.fgSecondary])
                        .help(parent?.path ?? unavailable.map { "Reconnect its disk or choose another location. Last used: \($0)" }
                              ?? "Choose where new anonymized batches will be saved.")
                }
                Spacer()
                Button("Choose Location…", action: choose).disabled(disabled)
                    .help("Choose an output location. Shift-Command-O.")
            }
            if explained { Text("A new Anonymized folder is created for each run. Source files stay intact.").foregroundStyle(palette[.fgSecondary]) }
        }
    }
}

struct BatchProgress: View {
    @Environment(\.lumenPalette) private var palette
    let title: String
    let detail: String
    let fraction: Double?
    let started: Date?
    var remaining: (Date) -> String? = { _ in nil }
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let fraction {
                Text(title).bold()
                LumenProgressBar(fraction)
                    .accessibilityElement()
                    .accessibilityLabel("Anonymization progress")
                    .accessibilityValue(detail)
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(title).bold()
                }
                .accessibilityElement(children: .combine)
            }
            HStack {
                Text(detail)
                Spacer()
                if let started {
                    TimelineView(.periodic(from: started, by: 1)) { context in
                        Text("Elapsed \(elapsedText(context.date.timeIntervalSince(started)))" + (remaining(context.date).map { " · " + $0 } ?? "")).monospacedDigit()
                    }
                }
            }
            .foregroundStyle(palette[.fgSecondary])
            .accessibilityElement(children: .combine)
        }
        .accessibilityIdentifier("batchProgress")
    }
}

struct CompletionView: View {
    @Environment(\.lumenPalette) private var palette
    let summary: CompletionSummary
    let labels: KeptLabels?
    let reveal: () -> Void
    let openReport: () -> Void
    let reviewLabels: () -> Void
    var saveSummary: (() -> Void)? = nil
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(palette[.statusSuccess]).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Batch complete").bold()
                    Text(summary.output.lastPathComponent).lineLimit(2).truncationMode(.middle)
                        .textSelection(.enabled).help(summary.output.path)
                    if let detail = summary.sidecarDetail { Text(detail).foregroundStyle(palette[.fgSecondary]).monospacedDigit() }
                    Text("\(counted(summary.patients, "patient")) · \(counted(summary.files, "file")) · \(summary.excluded.formatted()) excluded · \(elapsedText(summary.elapsed))")
                        .foregroundStyle(palette[.fgSecondary]).monospacedDigit()
                    if !summary.notes.isEmpty {
                        ScrollingWhenTight(spacing: 3) {
                            ForEach(summary.notes, id: \.self) { Text($0).foregroundStyle(palette[.fgSecondary]).fixedSize(horizontal: false, vertical: true) }
                        }
                    }
                    Text("Pixel text is not redacted. Review images and labels before sharing.")
                }
                .accessibilityElement(children: .combine)
                Spacer(minLength: 0)
            }
            HStack {
                Button("Reveal in Finder", action: reveal).help("Show the completed batch in Finder. Shift-Command-R.")
                Button("Open Report", action: openReport).help("Open the anonymization report. Option-Command-R.")
                if let labels {
                    Button("Review Labels…", action: reviewLabels).help("List the text labels kept in this output.")
                    if !labels.complete { Text("The list of labels is incomplete.").foregroundStyle(palette[.statusDanger]) }
                }
                if let saveSummary {
                    Button("Save Summary…", action: saveSummary).help("Save the counts and rules of this batch as a text file.")
                }
            }
        }
        .padding(10)
        .card(palette, fill: .statusSuccessBackground)
        .accessibilityIdentifier("completionSummary")
    }
}

struct BatchOptions: View {
    @Environment(\.lumenPalette) private var palette
    @ObservedObject var model: BatchModel
    private let explanation = "Optional MRI metadata allowlist. Writes generated JSON copies; source files stay intact. NIfTI images are not copied or cleaned."
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            // One row for all, so that options that are off take nothing from the smallest window.
            HStack(spacing: 8) {
                Toggle("Clean JSON sidecars", isOn: Binding(get: { model.cleanJSONSidecars }, set: model.setCleanJSONSidecars))
                    .disabled(model.busy).help(explanation)
                Toggle("Keep time intervals", isOn: Binding(get: { model.keepIntervals }, set: model.setKeepIntervals))
                    .disabled(model.busy).help(intervalWarning)
                Spacer()
                Text("Fit later batches (project key)").help(projectKeyExplanation)
                if let key = model.projectKey {
                    Text(key.lastPathComponent).bold().lineLimit(1).truncationMode(.middle).help(key.path)
                    Button("Remove", action: model.removeProjectKey).disabled(model.busy)
                        .help("Stop using this key. The file stays where it is.")
                } else {
                    Button("Choose Key…", action: model.chooseProjectKey).disabled(model.busy).help(projectKeyExplanation)
                    Button("Create Key…", action: model.createProjectKey).disabled(model.busy).help(projectKeyExplanation)
                }
            }
            .toggleStyle(.lumenCheckbox)
            if model.showsExplanations {
                Text(explanation).foregroundStyle(palette[.fgSecondary]).fixedSize(horizontal: false, vertical: true)
                if model.cleanJSONSidecars && !model.patientRows.isEmpty {
                    Text("\(counted(model.sidecarFiles, "JSON sidecar")) in the last batch check.").foregroundStyle(palette[.fgSecondary])
                }
            }
            if let note = model.projectKeyNote {
                Label(note, systemImage: "exclamationmark.triangle").fixedSize(horizontal: false, vertical: true)
            }
            if model.projectKey != nil && model.showsExplanations && model.errorMessage == nil {
                Text(projectKeyExplanation).foregroundStyle(palette[.fgSecondary]).fixedSize(horizontal: false, vertical: true)
            }
            if model.showsIntervalWarning { Text(intervalWarning).fixedSize(horizontal: false, vertical: true) }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(12).card(palette)
    }
}

struct PolicySummary: View {
    @Environment(\.lumenPalette) private var palette
    /// Only what has to be read before sharing.
    var brief = false
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            if !brief {
                Text("Identifier preserved in folder, PatientName and PatientID. New internal folder and file names.")
                Text("Series descriptions and sequence names retained; names, numbers and dates known from the files are replaced in them.")
                Text("Other patient identifiers, dates and private tags anonymized; only listed technical MR values stay.")
            }
            Text("Numerical identifiers remain linkable to your patient list. Pixel text is not redacted. Review images before sharing.").foregroundStyle(palette[.fgSecondary])
            if !brief { Text(acceptedTypes).foregroundStyle(palette[.fgSecondary]) }
        }
    }
}

struct LeaveOutChoices: View {
    let offer: LeaveOutOffer
    @ObservedObject var model: BatchModel
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(offer.choices) { choice in
                Toggle(choice.title, isOn: Binding(get: { model.leaveOut.contains(choice.part) },
                                                   set: { model.setLeaveOut(model.leaveOut.setting(choice.part, $0)) }))
                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
            }
        }
        .toggleStyle(.lumenCheckbox).disabled(model.busy)
        .help("Only whole series are left out. Damaged files, and files in a series with accepted files, can be left out only with their patient folder.")
    }
}

struct LabelReview: View {
    @Environment(\.lumenPalette) private var palette
    let kept: KeptLabels
    let copy: () -> Void
    let done: () -> Void
    @State private var search = ""
    var body: some View {
        let shown = kept.matching(search)
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 5) {
                    Text("Labels kept in this output").bold()
                    Text("Look for names, numbers and dates before sharing.").foregroundStyle(palette[.fgSecondary])
                }
                Spacer()
                TextField("Search labels", text: $search).textFieldStyle(.roundedBorder).frame(width: 220)
            }
            if let warning = kept.warning {
                Label(warning, systemImage: "exclamationmark.triangle.fill").bold().foregroundStyle(palette[.statusDanger]).fixedSize(horizontal: false, vertical: true)
            }
            Table(shown) {
                TableColumn("Attribute") { Text($0.attribute).help($0.attribute) }.width(min: 110, ideal: 140)
                TableColumn("Text") { Text($0.text).textSelection(.enabled).help($0.text) }.width(min: 160, ideal: 240)
                TableColumn("Files") { Text("\($0.files)").monospacedDigit() }.width(56)
                TableColumn("Patients") { Text("\($0.patients)").monospacedDigit() }.width(60)
                TableColumn("Folders") { Text($0.folderText).monospacedDigit().help($0.folderText) }.width(min: 90, ideal: 150)
            }
            Text("Not listed: coded values such as BodyPartExamined, numbers, and text in the images.").foregroundStyle(palette[.fgSecondary])
            HStack {
                Text(search.isEmpty ? counted(kept.labels.count, "label") : "\(shown.count.formatted()) of \(counted(kept.labels.count, "label"))")
                    .foregroundStyle(palette[.fgSecondary]).monospacedDigit()
                Spacer()
                Button("Copy List", action: copy).help("Copy the whole list as a table.")
                Button("Done", action: done).buttonStyle(.lumenPrimary).keyboardShortcut(.defaultAction)
            }
        }
        .buttonStyle(.lumenQuiet)
        .font(.custom("Arial", size: 13)).lumenMetrics(.dicomAnonymizer)
        .foregroundStyle(palette[.fgPrimary])
        .padding(20)
        .frame(width: 740, height: 520)
        .background(palette[.bgWindow])
    }
}

struct BatchView: View {
    @Environment(\.lumenPalette) private var palette
    /// The smallest window. Every state has to fit it.
    static let smallest = CGSize(width: 780, height: 800)
    @ObservedObject var model: BatchModel
    var body: some View {
        content
            .frame(minWidth: Self.smallest.width, idealWidth: Self.smallest.width, maxWidth: .infinity,
                   minHeight: Self.smallest.height, idealHeight: Self.smallest.height, maxHeight: .infinity, alignment: .top)
            .background(palette[.bgWindow])
            .onDrop(of: [.fileURL], isTargeted: nil, perform: model.acceptDrop)
            .sheet(isPresented: $model.reviewingLabels) {
                if let kept = model.keptLabels { LabelReview(kept: kept, copy: model.copyLabels) { model.reviewingLabels = false } }
            }
            .alert("Stop this batch?", isPresented: $model.confirmingCancel) {
                Button("Continue Processing", role: .cancel) {}
                Button("Stop Processing", role: .destructive, action: model.cancel)
            } message: { Text(model.cancelQuestion) }
            .alert("Use these folder numbers?", isPresented: $model.confirmingRecordNumbers) {
                Button("Cancel", role: .cancel) {}
                Button("Use These Numbers", action: model.confirmRecordNumbers)
            } message: {
                Text((recordNumberNote(model.includedRecordNumbers) ?? "") + " It is better to cancel, rename the folders with study numbers and check again.")
            }
            .alert("Choose another place", isPresented: $model.refusingSummaryPlace) {
                Button("OK", role: .cancel) {}
            } message: { Text("Choose a place outside the batch folder and the output folder. A file added to the output makes its verification fail.") }
            .alert("Dismiss this notice?", isPresented: $model.confirmingDismiss) {
                Button("Cancel", role: .cancel) {}
                Button("Dismiss", action: model.dismissNotice)
            } message: { Text(model.dismissQuestion) }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in model.recheckSavedOutput() }
    }

    /// Everything in the window. The layout tests measure it without the frame that fills the window.
    var content: some View {
        // A finished run's summary and a problem with choices are tall: closer spacing keeps them and both options inside the smallest window.
        VStack(alignment: .leading, spacing: model.summary == nil && model.errorMessage == nil ? 16 : 11) {
            BatchHeader()
            if let source = model.source {
                HStack {
                    Label(source.lastPathComponent, systemImage: "folder")
                        .lineLimit(1).truncationMode(.middle).help(source.path)
                    Spacer()
                    Button("Change Folder…", action: model.chooseSource).disabled(model.busy)
                        .help("Choose a different batch folder. Command-O.")
                }
            } else {
                FolderInput(source: nil, busy: model.busy, choose: model.chooseSource, acceptDrop: model.acceptDrop)
            }
            if model.errorMessage == nil {
                PatientPreview(model: model).layoutPriority(-1)        // the summary's notes get the room first
            }
            OutputSection(parent: model.outputParent, unavailable: model.unavailableOutput, disabled: model.busy, explained: model.showsExplanations, choose: model.chooseOutput)
            BatchOptions(model: model)
            Rectangle().fill(palette[.borderSubtle]).frame(height: 1)
            // With a project key, its explanation takes the room.
            if model.errorMessage == nil && model.summary == nil { PolicySummary(brief: model.needsRoomForWarnings || model.projectKey != nil) }
            if let error = model.errorMessage {
                VStack(alignment: .leading, spacing: 6) {
                    ViewThatFits(in: .vertical) {
                        recoveryText(error)
                        ScrollView { recoveryText(error) }.scrollIndicators(.visible)
                    }
                    .frame(minHeight: 30, alignment: .topLeading).layoutPriority(1)
                    if let location = model.problemURL ?? (model.problem == .output ? model.outputParent : model.source) {
                        Text("\(model.problem == .output ? "Location" : "Folder"): \(location.path)")
                            .lineLimit(2).truncationMode(.middle).textSelection(.enabled).help(location.path)
                    }
                    if let offer = model.leaveOutOffer {
                        LeaveOutChoices(offer: offer, model: model).padding(.vertical, 4)
                    }
                    if model.problem == .processing, let detail = model.appliedLeaveOut.detail {
                        LeftOutLine(text: "Already left out: \(detail).", model: model)
                    }
                    HStack {
                        Button(model.recoveryTitle, action: model.recover).disabled(model.busy)
                        if model.canRetryOutput { Button("Try Again", action: model.retryOutput) }
                        if model.canShowProblemFolder { Button("Show in Finder", action: model.showProblemFolder) }
                        if model.canDismissNotice { Button("Dismiss…", action: model.requestDismissNotice) }
                        if model.problem == .report {
                            Button("Dismiss", action: model.dismissReportProblem)
                        } else if model.problem == .processing {
                            if model.source != nil { Button("Choose Folder…", action: model.chooseSource).disabled(model.busy) }
                            Button("Choose Location…", action: model.chooseOutput).disabled(model.busy)
                        }
                        if !model.problemPlaces.isEmpty {
                            Menu {
                                ForEach(model.problemPlaces.prefix(10)) { place in Button(place.text) { model.showInFinder(place) } }
                            } label: { Text("Show in Finder").font(.system(size: 13)) }  // a menu button clips Arial
                            .menuStyle(.button).fixedSize()
                        }
                        Spacer()
                        Button("Copy Details", action: model.copyErrorDetails)
                            .accessibilityHint("Copies the error message to the clipboard")
                    }
                    Spacer(minLength: 0)
                }
                .accessibilityIdentifier("batchError")
                .layoutPriority(1)
            }
            VStack(alignment: .leading, spacing: 8) {
                if model.busy && model.errorMessage == nil {
                    if model.scanning { ProgressView().controlSize(.small).accessibilityLabel(model.cancelling ? "Cancelling" : "Checking batch") }
                    else { BatchProgress(title: model.progressTitle, detail: model.progressDetail, fraction: model.progressFraction, started: model.runStarted, remaining: model.remaining) }
                }
                if let summary = model.summary, !model.busy && !model.hasBlockingProblem {
                    completion(summary)
                } else if !model.busy || model.scanning || model.errorMessage != nil {
                    // A run shows its progress in BatchProgress and its result in CompletionView.
                    Text(model.status).id(model.status).accessibilityIdentifier("batchStatus").textSelection(.enabled)
                }
            }
            if model.canForceStop { Text(model.forceStopExplanation).fixedSize(horizontal: false, vertical: true) }
            HStack {
                if model.busy {
                    Button(model.cancelling ? "Cancelling…" : "Cancel", action: model.requestCancel).keyboardShortcut(.cancelAction).disabled(model.cancelling)
                    if model.canForceStop { Button("Force Stop", action: model.forceStop) }
                }
                else if model.errorMessage == nil { Button("Check Again", action: model.scan).disabled(!model.canScan) }
                // In the button row, so that it takes no height from the smallest window.
                if let note = model.selectionNote {
                    Label(note, systemImage: "exclamationmark.triangle").lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }
                Spacer()
                if let output = model.completedOutput {
                    Button("Open Output") { NSWorkspace.shared.open(output) }.disabled(!model.canInspectOutput)
                }
                Button(action: model.anonymize) { HStack { LumenSymbol("lumen.anonymize"); Text("Anonymize Batch") } }
                    .buttonStyle(.lumenPrimary).keyboardShortcut(.defaultAction)
                    .disabled(!model.canAnonymize)
                    .accessibilityIdentifier("anonymizeBatch")
                    .accessibilityHint("Anonymizes the ticked patient folders. Shortcut: Command-Return.")
                    .help(model.canAnonymize ? "Create a new anonymized batch. Command-Return." : "Needs a checked batch with a ticked patient folder, and an output location.")
            }
        }
        .buttonStyle(.lumenQuiet)
        .font(.custom("Arial", size: 13)).lumenMetrics(.dicomAnonymizer)
        .foregroundStyle(palette[.fgPrimary])
        .padding(20)
    }

    // By itself, because the compiler cannot check all of the window's content in one piece.
    private func completion(_ summary: CompletionSummary) -> CompletionView {
        let save: (() -> Void)? = model.summaryText == nil ? nil : { model.chooseSummaryFile() }
        return CompletionView(summary: summary, labels: model.keptLabels, reveal: model.revealOutput, openReport: model.openReport,
                              reviewLabels: { model.reviewingLabels = true }, saveSummary: save)
    }

    private func recoveryText(_ error: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Label(model.problemTitle, systemImage: "exclamationmark.triangle.fill").bold().foregroundStyle(palette[.statusDanger])
            Text(error).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            Text(model.recoveryMessage).foregroundStyle(palette[.fgSecondary]).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
    }
}
