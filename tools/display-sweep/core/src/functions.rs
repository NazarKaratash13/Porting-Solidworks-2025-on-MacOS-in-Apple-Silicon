//! The numbers the function tests expect, and checks of the files SOLIDWORKS writes. Kept apart
//! from the Windows code so they are tested on any OS.

use std::f64::consts::PI;

/// The test block: 60 × 40 × 10 mm. Lengths are metres, as the SOLIDWORKS API takes them.
pub const BLOCK: [f64; 3] = [0.06, 0.04, 0.01];
pub const BLOCK_VOLUME: f64 = 0.06 * 0.04 * 0.01;

/// The block with a round hole of radius `r` through it.
pub fn holed_block(r: f64) -> f64 {
    BLOCK_VOLUME - PI * r * r * BLOCK[2]
}

/// The block with one edge of length `BLOCK[2]` rounded with radius `r`.
pub fn filleted_block(r: f64) -> f64 {
    BLOCK_VOLUME - (1.0 - PI / 4.0) * r * r * BLOCK[2]
}

/// The same edge cut at 45° with legs `d`.
pub fn chamfered_block(d: f64) -> f64 {
    BLOCK_VOLUME - d * d / 2.0 * BLOCK[2]
}

/// The block hollowed to walls `t` with the top face removed.
pub fn shelled_block(t: f64) -> f64 {
    BLOCK_VOLUME - (BLOCK[0] - 2.0 * t) * (BLOCK[1] - 2.0 * t) * (BLOCK[2] - t)
}

/// The block with round bosses of radius `r` standing `over` metres above it.
pub fn bossed_block(count: u32, r: f64, over: f64) -> f64 {
    BLOCK_VOLUME + f64::from(count) * PI * r * r * over
}

/// A ring of rectangular section turned about an axis.
pub fn ring(inner: f64, outer: f64, height: f64) -> f64 {
    PI * (outer * outer - inner * inner) * height
}

pub fn near(actual: f64, expected: f64, relative: f64) -> bool {
    (actual - expected).abs() <= expected.abs() * relative
}

/// Volume and triangle count of an STL file, binary or ASCII, in the file's own units.
pub fn stl_volume(bytes: &[u8]) -> Option<(f64, usize)> {
    let tetrahedron = |v: [[f64; 3]; 3]| {
        let [a, b, c] = v;
        (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
    };
    let count = bytes.get(80..84).map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]) as usize);
    if let Some(count) = count.filter(|n| *n > 0 && n.checked_mul(50).and_then(|s| s.checked_add(84)) == Some(bytes.len())) {
        let mut volume = 0.0;
        for t in bytes[84..].chunks_exact(50) {
            let f = |at: usize| f64::from(f32::from_le_bytes([t[at], t[at + 1], t[at + 2], t[at + 3]]));
            let vertex = |i: usize| [f(12 + i * 12), f(16 + i * 12), f(20 + i * 12)];
            volume += tetrahedron([vertex(0), vertex(1), vertex(2)]);
        }
        return Some((volume.abs(), count));
    }
    let text = std::str::from_utf8(bytes).ok()?;
    if !text.trim_start().starts_with("solid") {
        return None;
    }
    let mut vertices = Vec::new();
    for line in text.lines() {
        let mut words = line.split_whitespace();
        if words.next() == Some("vertex") {
            let mut v = [0.0; 3];
            for c in &mut v {
                *c = words.next()?.parse().ok()?;
            }
            vertices.push(v);
        }
    }
    if vertices.is_empty() || vertices.len() % 3 != 0 {
        return None;
    }
    let volume: f64 = vertices.chunks_exact(3).map(|t| tetrahedron([t[0], t[1], t[2]])).sum();
    Some((volume.abs(), vertices.len() / 3))
}

/// The STL holds a body of `expected` m³, whatever unit (mm, m, inch) the export option says.
pub fn check_stl(bytes: &[u8], expected: f64) -> Result<(), String> {
    let (volume, triangles) = stl_volume(bytes).ok_or("файл не читается как STL")?;
    let units = [1e9, 1.0, 1.0 / (0.0254_f64.powi(3))];
    if units.iter().any(|u| near(volume, expected * u, 0.01)) {
        Ok(())
    } else {
        Err(format!("объём сетки {volume:.4} ({triangles} треугольников) не равен объёму детали {:.1} мм³", expected * 1e9))
    }
}

/// The exchange formats: the file is whole, from its first line to its last.
pub fn check_export(extension: &str, bytes: &[u8]) -> Result<(), String> {
    let text = String::from_utf8_lossy(bytes);
    let ok = match extension {
        "step" => text.starts_with("ISO-10303-21") && text.contains("MANIFOLD_SOLID_BREP") && text.trim_end().ends_with("END-ISO-10303-21;"),
        "igs" => text.lines().last().is_some_and(|l| l.len() >= 73 && l.as_bytes().get(72) == Some(&b'T')),
        "x_t" => text.contains("TRANSMIT") || text.contains("PART1") || text.starts_with("**ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
        _ => !bytes.is_empty(),
    };
    if ok {
        Ok(())
    } else {
        Err(format!("файл {extension} ({} байт) пуст, оборван или без тела", bytes.len()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The twelve triangles of a box from the origin.
    fn box_triangles(s: [f32; 3]) -> Vec<[[f32; 3]; 3]> {
        let p = |i: usize| [if i & 1 == 0 { 0.0 } else { s[0] }, if i & 2 == 0 { 0.0 } else { s[1] }, if i & 4 == 0 { 0.0 } else { s[2] }];
        [[0, 2, 3, 1], [4, 5, 7, 6], [0, 1, 5, 4], [2, 6, 7, 3], [0, 4, 6, 2], [1, 3, 7, 5]]
            .iter()
            .flat_map(|q| [[p(q[0]), p(q[1]), p(q[2])], [p(q[0]), p(q[2]), p(q[3])]])
            .collect()
    }

    #[test]
    fn stl_volumes_are_read_binary_and_ascii_in_any_unit() {
        let triangles = box_triangles([60.0, 40.0, 10.0]);
        let mut binary = vec![0u8; 80];
        binary.extend((triangles.len() as u32).to_le_bytes());
        for t in &triangles {
            binary.extend([0u8; 12]);
            t.iter().flatten().for_each(|c| binary.extend(c.to_le_bytes()));
            binary.extend([0u8; 2]);
        }
        assert_eq!(check_stl(&binary, BLOCK_VOLUME), Ok(()));
        let mut ascii = String::from("solid test\n");
        for t in &triangles {
            ascii.push_str("facet normal 0 0 0\nouter loop\n");
            t.iter().for_each(|v| ascii.push_str(&format!("vertex {} {} {}\n", v[0] / 1000.0, v[1] / 1000.0, v[2] / 1000.0)));
            ascii.push_str("endloop\nendfacet\n");
        }
        ascii.push_str("endsolid\n");
        assert_eq!(check_stl(ascii.as_bytes(), BLOCK_VOLUME), Ok(()));
        // A missing face pair changes the volume; rubbish is not STL.
        assert!(check_stl(&binary[..binary.len() - 100], BLOCK_VOLUME).is_err());
        assert!(check_stl(ascii.as_bytes(), BLOCK_VOLUME * 2.0).is_err());
        assert!(check_stl(b"", BLOCK_VOLUME).is_err());
    }

    #[test]
    fn the_expected_volumes_are_the_hand_values() {
        let mm3 = |v: f64| v * 1e9;
        assert!(near(mm3(holed_block(0.01)), 20858.407, 1e-6));
        assert!(near(mm3(filleted_block(0.005)), 23946.350, 1e-6));
        assert!(near(mm3(chamfered_block(0.005)), 23875.0, 1e-9));
        assert!(near(mm3(shelled_block(0.002)), 7872.0, 1e-9));
        assert!(near(mm3(bossed_block(2, 0.004, 0.01)), 25005.310, 1e-6));
        assert!(near(mm3(ring(0.01, 0.02, 0.01)), 9424.778, 1e-6));
    }

    #[test]
    fn a_cut_off_export_is_noticed() {
        let step = b"ISO-10303-21;\nHEADER;\nDATA;\n#1=MANIFOLD_SOLID_BREP('',#2);\nENDSEC;\nEND-ISO-10303-21;\n";
        assert_eq!(check_export("step", step), Ok(()));
        assert!(check_export("step", &step[..40]).is_err());
        assert!(check_export("x_t", b"").is_err());
    }
}
