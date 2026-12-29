import AppKit
import FreefallClient
import SwiftUI
import Testing
@testable import FreefallApp

private func withAppearance(_ appearance: NSAppearance, _ check: () throws -> Void) throws {
    var result: Result<Void, Error> = .success(())
    appearance.performAsCurrentDrawingAppearance { result = Result(catching: check) }
    try result.get()
}

/// Every NSAppearance the popover can be drawn in, Increase Contrast included.
private let macAppearances: [NSAppearance.Name] = [.aqua, .darkAqua, .vibrantLight, .vibrantDark,
    .accessibilityHighContrastAqua, .accessibilityHighContrastDarkAqua,
    .accessibilityHighContrastVibrantLight, .accessibilityHighContrastVibrantDark]

private func isDark(_ appearance: NSAppearance) -> Bool {
    appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
}

private func luminance(_ color: Color) throws -> CGFloat {
    let rgb = try #require(NSColor(color).usingColorSpace(.sRGB))
    func linear(_ x: CGFloat) -> CGFloat {
        x <= 0.04045 ? x / 12.92 : pow((x + 0.055) / 1.055, 2.4)
    }
    return 0.2126 * linear(rgb.redComponent) + 0.7152 * linear(rgb.greenComponent) + 0.0722 * linear(rgb.blueComponent)
}

private func ratio(_ foreground: Color, _ background: Color) throws -> CGFloat {
    let a = try luminance(foreground), b = try luminance(background)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)
}

@MainActor @Test(arguments: macAppearances)
func popoverSuppliesItsOwnSurfaceOverLightAndDarkDesktops(_ name: NSAppearance.Name) throws {
    let suite = "test.freefall.popover." + UUID().uuidString
    let store = try #require(UserDefaults(suiteName: suite))
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    state.keyIsSaved = { _ in false }
    state.chatgptSignIn = .missing
    let appearance = try #require(NSAppearance(named: name))
    let scheme: ColorScheme = isDark(appearance) ? .dark : .light
    try withAppearance(appearance) {
        let reference = ImageRenderer(content: P.surface.frame(width: 12, height: 12)
            .environment(\.colorScheme, scheme))
        let swatch = NSBitmapImageRep(cgImage: try #require(reference.cgImage))
        let surface = try #require(swatch.colorAt(x: 3, y: 8)?.usingColorSpace(.sRGB))
        #expect(scheme == .dark ? surface.redComponent < 0.25 : surface.redComponent > 0.9)
        for backdrop in [Color.white, .black] {
            let renderer = ImageRenderer(content: PopoverView(state: state)
                .background(backdrop).environment(\.colorScheme, scheme))
            let bitmap = NSBitmapImageRep(cgImage: try #require(renderer.cgImage))
            // The inset beside the header is painted by the popover itself.
            let pixel = try #require(bitmap.colorAt(x: 3, y: 8)?.usingColorSpace(.sRGB))
            #expect(abs(pixel.redComponent - surface.redComponent) < 0.005, "\(name.rawValue) over \(backdrop)")
            #expect(abs(pixel.greenComponent - surface.greenComponent) < 0.005, "\(name.rawValue) over \(backdrop)")
            #expect(abs(pixel.blueComponent - surface.blueComponent) < 0.005, "\(name.rawValue) over \(backdrop)")
        }
    }
}

/// Every colour the popover sets on words, on both surfaces it paints.
private let popoverTextColors: [(String, Color)] = [("ink", P.ink), ("ink2", P.ink2), ("ink3", P.ink3),
    ("cutawayInk", P.cutawayInk), ("holdInk", P.holdInk)]

@MainActor @Test(arguments: macAppearances)
func popoverTextContrastAcrossMacAppearances(_ name: NSAppearance.Name) throws {
    let appearance = try #require(NSAppearance(named: name))
    try withAppearance(appearance) {
        var row: [String] = []
        for (surfaceName, surface) in [("surface", P.surface), ("sunken", P.surfaceSunken)] {
            for (inkName, ink) in popoverTextColors {
                let contrast = try ratio(ink, surface)
                row.append("\(inkName)/\(surfaceName) \(String(format: "%.2f", contrast))")
                #expect(contrast >= 4.5, "\(name.rawValue): \(inkName) on \(surfaceName) is \(contrast):1")
            }
        }
        // A solid label shape samples the actual ButtonStyle without font antialiasing.
        let button = Button(action: {}) { Rectangle().frame(width: 10, height: 10) }
            .buttonStyle(PrimaryButton())
        let bitmap = NSBitmapImageRep(cgImage: try #require(ImageRenderer(content: button).cgImage))
        let ink = try #require(bitmap.colorAt(x: bitmap.pixelsWide / 2, y: bitmap.pixelsHigh / 2))
        for (orangeName, orange) in [("canopyHi", P.canopyHi), ("canopy", P.canopy), ("canopyDeep", P.canopyDeep)] {
            let contrast = try ratio(Color(nsColor: ink), orange)
            row.append("button/\(orangeName) \(String(format: "%.2f", contrast))")
            #expect(contrast >= 4.5, "\(name.rawValue): button label on \(orangeName) is \(contrast):1")
        }
        print("CONTRAST \(name.rawValue): " + row.joined(separator: ", "))
    }
}
