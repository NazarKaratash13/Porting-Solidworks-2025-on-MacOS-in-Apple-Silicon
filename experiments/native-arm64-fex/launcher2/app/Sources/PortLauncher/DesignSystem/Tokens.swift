import AppKit
import SwiftUI

// The design tokens of the prototype (SOLIDWORKS-Prototype-v2.html). Views use only these: a new screen
// that follows the grid and the palette looks like the rest without anyone measuring pixels.

/// Spacing on a 4-point grid.
enum Space {
    static let xxs: CGFloat = 2
    static let xs: CGFloat = 4
    static let s: CGFloat = 8
    static let m: CGFloat = 12
    static let l: CGFloat = 16
    static let xl: CGFloat = 24
    static let xxl: CGFloat = 32
    static let xxxl: CGFloat = 48
}

enum Radius {
    static let s: CGFloat = 6
    static let m: CGFloat = 8
    static let l: CGFloat = 12
    static let xl: CGFloat = 14
}

/// Sizes of the layout grid.
enum Metrics {
    static let windowDefault = CGSize(width: 1120, height: 720)
    static let windowMinimum = CGSize(width: 980, height: 640)
    static let installerSize = CGSize(width: 920, height: 608)
    static let topBarHeight: CGFloat = 62
    static let launchStripHeight: CGFloat = 52
    static let trafficLightsInset: CGFloat = 78
    /// The files column; the inspector takes the rest.
    static let fileColumn: CGFloat = 546
    static let fileRowHeight: CGFloat = 50
    static let fileTile = CGSize(width: 165, height: 151)
    static let pageMaxWidth: CGFloat = 900
    static let pagePadding: CGFloat = 72
    static let controlHeight: CGFloat = 37
    static let smallControlHeight: CGFloat = 29
    static let settingsRowHeight: CGFloat = 48
    static let listRowHeight: CGFloat = 76
}

enum Typography {
    static let pageTitle = Font.system(size: 26, weight: .semibold)
    static let sectionTitle = Font.system(size: 17, weight: .semibold)
    static let columnTitle = Font.system(size: 22, weight: .bold)
    static let inspectorTitle = Font.system(size: 21, weight: .semibold)
    static let rowTitle = Font.system(size: 15, weight: .medium)
    static let body = Font.system(size: 14)
    static let bodyStrong = Font.system(size: 14, weight: .semibold)
    static let label = Font.system(size: 14, weight: .medium)
    static let caption = Font.system(size: 12.5)
    static let small = Font.system(size: 12)
    static let mono = Font.system(size: 13, design: .monospaced)
    static let button = Font.system(size: 14, weight: .semibold)
    static let tab = Font.system(size: 14, weight: .medium)
}

extension Color {
    /// A color with a light and a dark value, resolved by the window's appearance.
    init(light: UInt32, dark: UInt32, lightAlpha: CGFloat = 1, darkAlpha: CGFloat = 1) {
        self.init(nsColor: NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            let v = isDark ? dark : light
            return NSColor(srgbRed: CGFloat((v >> 16) & 0xff) / 255, green: CGFloat((v >> 8) & 0xff) / 255,
                           blue: CGFloat(v & 0xff) / 255, alpha: isDark ? darkAlpha : lightAlpha)
        })
    }

    init(hex: String) {
        let v = UInt32(hex.trimmingCharacters(in: CharacterSet(charactersIn: "#")), radix: 16) ?? 0x888888
        self.init(.sRGB, red: Double((v >> 16) & 0xff) / 255, green: Double((v >> 8) & 0xff) / 255, blue: Double(v & 0xff) / 255)
    }
}

/// The palette (CSS variables of the prototype, light / dark).
enum Palette {
    static let ink = Color(light: 0x1d2024, dark: 0xf2f2f1)
    static let sub = Color(light: 0x565c63, dark: 0xb7b9ba)
    static let quiet = Color(light: 0x5b6269, dark: 0xb9bec5)
    static let line = Color(light: 0xd3d5d7, dark: 0x3b3c3f)
    static let face = Color(light: 0xffffff, dark: 0x393a3c)
    static let paper = Color(light: 0xffffff, dark: 0x222326)
    static let field = Color(light: 0xedeff0, dark: 0x343537)
    static let selection = Color(light: 0xf7eae5, dark: 0x45312e)
    static let panel = Color(light: 0xf3f4f4, dark: 0x1a1b1e)
    static let active = Color(light: 0xa63626, dark: 0xf19580)
    static let accent = Color(light: 0xa33424, dark: 0xb13c2a)
    static let background = Color(light: 0xe2e4e6, dark: 0x111214)
    static let surface = Color(light: 0xffffff, dark: 0x2c2d30)
    static let hover = Color(light: 0x151515, dark: 0xffffff, lightAlpha: 0.05, darkAlpha: 0.06)
    static let pressed = Color(light: 0x000000, dark: 0xffffff, lightAlpha: 0.08, darkAlpha: 0.1)
    static let toggleOn = Color(light: 0x282a2d, dark: 0xe6e6e5)
    static let toggleOff = Color(light: 0xb4b8bc, dark: 0x5d6067)
    static let success = Color(light: 0x2f7d4f, dark: 0x8fd1a6)
    static let warning = Color(light: 0xb4461f, dark: 0xf19580)
    static let scrim = Color.black.opacity(0.32)
    static let heat: [Color] = [
        Color(light: 0xe4e6e8, dark: 0x3a3c40),
        Color(light: 0xf3c9be, dark: 0x5c2a24),
        Color(light: 0xe79a86, dark: 0x8a3226),
        Color(light: 0xd2604a, dark: 0xc23b2a),
        Color(light: 0xa63626, dark: 0xff4a3d),
    ]
    /// The same levels for thin bars on a button, where the low ones of `heat` cannot be told from it.
    static let bars: [Color] = [
        Color(light: 0xb4b8bc, dark: 0x7a7d82),
        Color(light: 0xf3c9be, dark: 0xa34a3c),
        Color(light: 0xe79a86, dark: 0xd2523f),
        Color(light: 0xd2604a, dark: 0xd2523f),
        Color(light: 0xa63626, dark: 0xff6a5a),
    ]
}

/// Motion: short and calm; turned off with "Reduce motion".
enum Motion {
    static let quick = Animation.easeOut(duration: 0.14)
    static let standard = Animation.easeInOut(duration: 0.22)
}
