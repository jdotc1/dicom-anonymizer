import SwiftUI
import LumenUI

extension LumenMetrics {
    static var dicomAnonymizer: LumenMetrics {
        var metrics = LumenMetrics.standard
        let body = Font.custom("Arial", size: 13)
        metrics.typography = .init(title2: body.weight(.semibold), title3: body.weight(.semibold),
            headline: body.weight(.semibold), body: body, bodyEmphasized: body.weight(.medium),
            callout: body, subheadline: body, footnote: body, caption: body,
            captionEmphasized: body.weight(.medium), sectionLabel: body.weight(.medium),
            monoCaption: .system(size: 13, design: .monospaced),
            monoSmall: .system(size: 13, design: .monospaced), display: body.weight(.semibold))
        metrics.typography.stat = body.weight(.semibold).monospacedDigit()
        return metrics
    }
}
