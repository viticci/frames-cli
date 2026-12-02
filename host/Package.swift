// swift-tools-version: 6.0

import PackageDescription

let package = Package(
    name: "FramesCapabilityHost",
    platforms: [
        .macOS(.v15),
    ],
    products: [
        .executable(name: "FramesCapabilityHost", targets: ["FramesCapabilityHost"]),
    ],
    targets: [
        // Everything that does not need AppKit or a live socket: framing,
        // job validation, the status lock, paths. Kept apart so tests can
        // exercise it directly.
        .target(name: "FramesHostCore"),
        .executableTarget(
            name: "FramesCapabilityHost",
            dependencies: ["FramesHostCore"],
            linkerSettings: [
                .linkedFramework("AppKit"),
            ]
        ),
        .testTarget(
            name: "FramesHostCoreTests",
            dependencies: ["FramesHostCore"]
        ),
    ]
)
