import LumenTokens

extension LumenToken {
    static let deidRetained: LumenToken = "deid.retained"
    static let deidRemoved: LumenToken = "deid.removed"
}

extension LumenPack {
    static let dicomAnonymizer: LumenPack = {
        let light: LumenPalette = [
            .accent: "#00777B", .accentSubtle: "#E1F3F2",
            .accentFilled: "#00585C", .accentFilledForeground: "#FFFFFF",
            .deidRetained: "#00777B"
        ]
        let dark: LumenPalette = [
            .accent: "#00CFD1", .accentSubtle: "#0C2425",
            .accentFilled: "#00585C", .accentFilledForeground: "#FFFFFF",
            .deidRetained: "#00CFD1"
        ]
        return LumenPack(id: "dicomAnonymizer", tokens: [
            LumenTokenSpec(.deidRetained, group: "De-identification", fallback: .token(.accent),
                           contrast: [.text(on: .bgCanvas), .text(on: .bgWindow)]),
            LumenTokenSpec(.deidRemoved, group: "De-identification", fallback: .token(.fgSecondary),
                           contrast: [.text(on: .bgCanvas), .text(on: .bgWindow)])
        ], themeValues: [
            LumenThemes.standardID: LumenThemeValues(light: light, dark: dark,
                lightHighContrast: light, darkHighContrast: dark),
            LumenThemes.midnightID: LumenThemeValues(dark: dark, darkHighContrast: dark),
            LumenThemes.contrastID: LumenThemeValues(light: light, dark: dark)
        ], hidesThemes: [LumenThemes.ultravioletID])
    }()
}

enum DICOMTheme {
    static let registry = LumenRegistry(packs: [.core, .dicomAnonymizer])
}
