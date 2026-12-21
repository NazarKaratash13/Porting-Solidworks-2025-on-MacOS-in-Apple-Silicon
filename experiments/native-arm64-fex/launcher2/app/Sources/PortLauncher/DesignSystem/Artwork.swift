import PortKit
import SwiftUI

/// The mark of a product, drawn in code (no image assets to keep in sync). `glyph` comes from the catalog.
struct ProductGlyph: View {
    let glyph: String
    var accent: Color = Palette.accent
    var size: CGFloat = 28

    var body: some View {
        switch glyph {
        case "stripes":
            Stripes()
                .fill(LinearGradient(colors: [Color(hex: "#F08A68"), Color(hex: "#C8432F")], startPoint: .top, endPoint: .bottom))
                .frame(width: size, height: size * 0.82)
        case let g where g.hasPrefix("letter-"):
            VStack(spacing: size * 0.06) {
                Text(String(g.dropFirst(7)).uppercased())
                    .font(.system(size: size * 0.82, weight: .heavy, design: .default))
                    .foregroundStyle(Palette.ink)
                Rectangle().fill(Palette.ink).frame(width: size * 0.7, height: size * 0.08)
            }
            .frame(width: size, height: size)
        default:
            RoundedRectangle(cornerRadius: size * 0.22).fill(accent).frame(width: size, height: size)
        }
    }

    /// Three slanted bars, the product mark of the prototype.
    struct Stripes: Shape {
        func path(in r: CGRect) -> Path {
            var p = Path()
            let bar = r.height * 0.2
            let gap = r.height * 0.13
            let slant = r.width * 0.32
            for i in 0..<3 {
                let y = r.minY + CGFloat(i) * (bar + gap) + (i == 0 ? 0 : 0)
                let inset = CGFloat(i) * r.width * 0.1
                p.move(to: CGPoint(x: r.minX + slant + inset * 0.3, y: y))
                p.addLine(to: CGPoint(x: r.maxX - inset * 0.6, y: y))
                p.addLine(to: CGPoint(x: r.maxX - slant - inset * 0.6, y: y + bar))
                p.addLine(to: CGPoint(x: r.minX + inset * 0.3, y: y + bar))
                p.closeSubpath()
            }
            return p
        }
    }
}

extension ProductGlyph {
    init(product: Product?, size: CGFloat = 28) {
        self.init(glyph: product?.glyph ?? "stripes", accent: Color(hex: product?.accent ?? "#C8432F"), size: size)
    }
}

/// The mark of a program: its product's, or a window for a Windows program the user added.
struct ProgramGlyph: View {
    @Environment(AppModel.self) private var model
    let program: Program
    var size: CGFloat = 28

    var body: some View {
        if program.isCustom {
            Image(systemName: "macwindow")
                .font(.system(size: size * 0.62, weight: .medium))
                .foregroundStyle(Palette.sub)
                .frame(width: size, height: size)
                .background(Palette.field, in: RoundedRectangle(cornerRadius: size * 0.22, style: .continuous))
        } else {
            ProductGlyph(product: model.product(program.product), size: size)
        }
    }
}

/// The document outline shown when a file has no stored picture.
struct DocumentOutline: View {
    var kind: String = "part"
    var size: CGFloat = 40
    var body: some View {
        Image(systemName: icon)
            .font(.system(size: size * 0.62, weight: .light))
            .foregroundStyle(Palette.quiet)
            .frame(width: size, height: size)
    }

    var icon: String {
        switch kind {
        case "assembly": "square.stack.3d.up"
        case "drawing": "doc.richtext"
        case "project": "folder"
        default: "cube"
        }
    }
}

/// The small x/y/z triad under the 3D preview.
struct AxisTriad: View {
    var body: some View {
        Canvas { ctx, size in
            let o = CGPoint(x: 8, y: size.height - 8)
            var p = Path()
            p.move(to: o); p.addLine(to: CGPoint(x: o.x, y: o.y - 20))
            p.move(to: o); p.addLine(to: CGPoint(x: o.x + 14, y: o.y - 6))
            p.move(to: o); p.addLine(to: CGPoint(x: o.x + 16, y: o.y + 4))
            ctx.stroke(p, with: .color(Palette.sub), lineWidth: 1)
            ctx.draw(Text("Z").font(.system(size: 8)).foregroundStyle(Palette.sub), at: CGPoint(x: o.x, y: o.y - 26))
            ctx.draw(Text("Y").font(.system(size: 8)).foregroundStyle(Palette.sub), at: CGPoint(x: o.x + 19, y: o.y - 8))
            ctx.draw(Text("X").font(.system(size: 8)).foregroundStyle(Palette.sub), at: CGPoint(x: o.x + 21, y: o.y + 6))
        }
        .frame(width: 34, height: 40)
        .accessibilityHidden(true)
    }
}

/// The technical drawing of a shaft in the installer's sidebar.
struct BlueprintShaft: View {
    var body: some View {
        Canvas { ctx, size in
            let w = size.width, h = size.height
            let midY = h * 0.55
            let line = GraphicsContext.Shading.color(Palette.sub.opacity(0.9))
            // Profile: steps of the shaft (x from, x to, half height).
            let steps: [(CGFloat, CGFloat, CGFloat)] = [(0.02, 0.28, 0.07), (0.28, 0.4, 0.14), (0.4, 0.56, 0.24), (0.56, 0.86, 0.1), (0.86, 0.98, 0.05)]
            var body = Path()
            for (a, b, r) in steps {
                body.addRect(CGRect(x: w * a, y: midY - h * r, width: w * (b - a), height: h * r * 2))
            }
            ctx.stroke(body, with: line, lineWidth: 1)
            // Hatching of the section.
            var hatch = Path()
            var x: CGFloat = w * 0.02
            while x < w * 0.98 {
                hatch.move(to: CGPoint(x: x, y: midY + h * 0.05)); hatch.addLine(to: CGPoint(x: x + 6, y: midY - h * 0.03))
                x += 5
            }
            ctx.stroke(hatch, with: .color(Palette.sub.opacity(0.35)), lineWidth: 0.6)
            // Center line.
            var center = Path()
            center.move(to: CGPoint(x: 0, y: midY)); center.addLine(to: CGPoint(x: w, y: midY))
            ctx.stroke(center, with: .color(Palette.sub.opacity(0.6)), style: StrokeStyle(lineWidth: 0.6, dash: [8, 3, 2, 3]))
            // Dimensions.
            func dim(_ a: CGFloat, _ b: CGFloat, _ y: CGFloat, _ label: String) {
                var d = Path()
                d.move(to: CGPoint(x: w * a, y: y)); d.addLine(to: CGPoint(x: w * b, y: y))
                d.move(to: CGPoint(x: w * a, y: y - 5)); d.addLine(to: CGPoint(x: w * a, y: y + 5))
                d.move(to: CGPoint(x: w * b, y: y - 5)); d.addLine(to: CGPoint(x: w * b, y: y + 5))
                ctx.stroke(d, with: .color(Palette.sub.opacity(0.8)), lineWidth: 0.7)
                ctx.draw(Text(label).font(.system(size: 9)).foregroundStyle(Palette.sub), at: CGPoint(x: w * (a + b) / 2, y: y - 7))
            }
            dim(0.02, 0.28, h * 0.12, "33")
            dim(0.28, 0.56, h * 0.12, "38")
            dim(0.02, 0.98, h * 0.96, "99")
        }
        .accessibilityHidden(true)
    }
}
