// swift-tools-version: 6.4
import PackageDescription

let package = Package(
    name: "DICOMAnonymizer",
    platforms: [.macOS(.v27)],
    products: [.executable(name: "DICOMAnonymizer2", targets: ["DICOMAnonymizer2"])],
    dependencies: [.package(url: "https://github.com/jdotc1/Lumen", exact: "2.1.3")],
    targets: [
        .executableTarget(name: "DICOMAnonymizer2", dependencies: [
            .product(name: "LumenUI", package: "Lumen"),
            .product(name: "LumenTokens", package: "Lumen")
        ], path: "Sources", swiftSettings: [.unsafeFlags(["-warnings-as-errors"])])
    ],
    swiftLanguageModes: [.v6]
)
