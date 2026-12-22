//! Part 2: compare what SOLIDWORKS rendered itself (SaveBMP) with what macOS shows.
//!
//! Backgrounds differ (SaveBMP may be white, the screen has a gradient), so the comparison
//! looks at "ink": pixels that stand out from their neighbourhood, which are the lines, edges
//! and text of the drawing. Ink SOLIDWORKS drew that the screen lacks is a display bug.
//! Thresholds here are first guesses; they were tuned on synthetic images only.

use image::{Rgb, RgbImage};
use serde::Serialize;

#[derive(Debug, Clone, Serialize)]
pub struct Options {
    /// Half-size of the neighbourhood that defines "background", in pixels.
    pub radius: u32,
    /// Max channel distance from the neighbourhood mean that counts as ink.
    pub threshold: u8,
    /// Tolerance for antialiasing and one-pixel offsets.
    pub dilate: u32,
    /// Largest offset searched between the two images.
    pub max_shift: i32,
    pub tile: u32,
    /// Fractions [left, top, right, bottom] left out of the comparison, such as the heads-up
    /// view toolbar and the orientation triad, which SaveBMP may or may not include.
    pub ignore: Vec<[f32; 4]>,
}

impl Default for Options {
    fn default() -> Self {
        Options {
            radius: 10,
            threshold: 40,
            dilate: 2,
            max_shift: 4,
            tile: 32,
            ignore: vec![[0.0, 0.0, 1.0, 0.09], [0.0, 0.80, 0.16, 1.0]],
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum Verdict {
    /// The screen shows what SOLIDWORKS drew.
    Match,
    /// SOLIDWORKS drew lines or text the screen does not show.
    Missing,
    /// The view area on screen is empty while SOLIDWORKS drew something.
    Blank,
    /// The screen shows marks SOLIDWORKS did not draw (garbage, stale frame).
    Extra,
    /// The reference itself has too little to compare.
    Inconclusive,
}

#[derive(Debug, Clone, Serialize)]
pub struct Comparison {
    pub verdict: Verdict,
    pub reference_ink: u32,
    pub screen_ink: u32,
    /// Share of reference ink the screen also has.
    pub recall: f32,
    /// Share of screen ink the reference also has.
    pub precision: f32,
    pub shift: (i32, i32),
    /// Tiles as [left, top, right, bottom] in reference pixels.
    pub missing_tiles: Vec<[u32; 4]>,
    pub extra_tiles: Vec<[u32; 4]>,
}

struct Mask {
    w: u32,
    h: u32,
    bits: Vec<bool>,
}

impl Mask {
    fn get(&self, x: i64, y: i64) -> bool {
        x >= 0 && y >= 0 && (x as u32) < self.w && (y as u32) < self.h && self.bits[(y as u32 * self.w + x as u32) as usize]
    }
    fn count(&self) -> u32 {
        self.bits.iter().filter(|&&b| b).count() as u32
    }
}

fn ink(image: &RgbImage, options: &Options) -> Mask {
    let (w, h) = image.dimensions();
    let stride = (w + 1) as usize;
    // Integral images per channel.
    let mut sums = vec![[0u64; 3]; stride * (h as usize + 1)];
    for y in 0..h {
        let mut row = [0u64; 3];
        for x in 0..w {
            let p = image.get_pixel(x, y).0;
            for c in 0..3 {
                row[c] += p[c] as u64;
                sums[(y as usize + 1) * stride + x as usize + 1][c] = sums[y as usize * stride + x as usize + 1][c] + row[c];
            }
        }
    }
    let r = options.radius as i64;
    let mut bits = vec![false; (w * h) as usize];
    for y in 0..h as i64 {
        let (y0, y1) = ((y - r).max(0) as usize, ((y + r + 1).min(h as i64)) as usize);
        for x in 0..w as i64 {
            let (x0, x1) = ((x - r).max(0) as usize, ((x + r + 1).min(w as i64)) as usize);
            let area = ((y1 - y0) * (x1 - x0)) as u64;
            let p = image.get_pixel(x as u32, y as u32).0;
            let mut worst = 0u64;
            for c in 0..3 {
                let total = sums[y1 * stride + x1][c] + sums[y0 * stride + x0][c] - sums[y0 * stride + x1][c] - sums[y1 * stride + x0][c];
                let mean = total / area;
                worst = worst.max((p[c] as u64).abs_diff(mean));
            }
            bits[(y as u32 * w + x as u32) as usize] = worst > options.threshold as u64;
        }
    }
    Mask { w, h, bits }
}

fn dilate(mask: &Mask, r: u32) -> Mask {
    let r = r as i64;
    let mut bits = vec![false; mask.bits.len()];
    for y in 0..mask.h as i64 {
        for x in 0..mask.w as i64 {
            if mask.get(x, y) {
                for dy in -r..=r {
                    for dx in -r..=r {
                        let (nx, ny) = (x + dx, y + dy);
                        if nx >= 0 && ny >= 0 && (nx as u32) < mask.w && (ny as u32) < mask.h {
                            bits[(ny as u32 * mask.w + nx as u32) as usize] = true;
                        }
                    }
                }
            }
        }
    }
    Mask { w: mask.w, h: mask.h, bits }
}

fn ignored(options: &Options, w: u32, h: u32) -> Vec<bool> {
    let mut out = vec![false; (w * h) as usize];
    for [l, t, r, b] in &options.ignore {
        let (x0, y0) = ((l * w as f32) as u32, (t * h as f32) as u32);
        let (x1, y1) = (((r * w as f32).ceil() as u32).min(w), ((b * h as f32).ceil() as u32).min(h));
        for y in y0..y1 {
            for x in x0..x1 {
                out[(y * w + x) as usize] = true;
            }
        }
    }
    out
}

/// Compare a reference rendering with the screen. The screen must already be cropped to the
/// view and scaled to the reference size.
pub fn compare(reference: &RgbImage, screen: &RgbImage, options: &Options) -> Comparison {
    assert_eq!(reference.dimensions(), screen.dimensions(), "scale the screen crop to the reference first");
    let (w, h) = reference.dimensions();
    let skip = ignored(options, w, h);
    let mut ref_ink = ink(reference, options);
    let mut scr_ink = ink(screen, options);
    for (i, &s) in skip.iter().enumerate() {
        if s {
            ref_ink.bits[i] = false;
            scr_ink.bits[i] = false;
        }
    }
    let reference_ink = ref_ink.count();
    let screen_ink = scr_ink.count();
    let near_screen = dilate(&scr_ink, 1);
    // Find the offset that best lines the two up.
    let mut best: ((i32, i32), u32) = ((0, 0), 0);
    for dy in -options.max_shift..=options.max_shift {
        for dx in -options.max_shift..=options.max_shift {
            let mut covered = 0;
            for y in (0..h as i64).step_by(2) {
                for x in (0..w as i64).step_by(2) {
                    if ref_ink.get(x, y) && near_screen.get(x + dx as i64, y + dy as i64) {
                        covered += 1;
                    }
                }
            }
            let better = covered > best.1 || (covered == best.1 && dx.abs() + dy.abs() < best.0 .0.abs() + best.0 .1.abs());
            if better {
                best = ((dx, dy), covered);
            }
        }
    }
    let (dx, dy) = best.0;
    let wide_screen = dilate(&scr_ink, options.dilate);
    let wide_ref = dilate(&ref_ink, options.dilate);
    let tile = options.tile.max(8);
    let (tw, th) = (w.div_ceil(tile), h.div_ceil(tile));
    let mut tiles = vec![[0u32; 4]; (tw * th) as usize]; // ref ink, missing, screen ink, extra
    let mut covered = 0u32;
    let mut matched_screen = 0u32;
    for y in 0..h as i64 {
        for x in 0..w as i64 {
            let t = ((y as u32 / tile) * tw + x as u32 / tile) as usize;
            if ref_ink.get(x, y) {
                tiles[t][0] += 1;
                if wide_screen.get(x + dx as i64, y + dy as i64) {
                    covered += 1;
                } else {
                    tiles[t][1] += 1;
                }
            }
            if scr_ink.get(x + dx as i64, y + dy as i64) {
                tiles[t][2] += 1;
                if wide_ref.get(x, y) {
                    matched_screen += 1;
                } else {
                    tiles[t][3] += 1;
                }
            }
        }
    }
    let min_ink = (tile * tile / 50).max(12);
    let rect = |t: usize| {
        let (tx, ty) = (t as u32 % tw, t as u32 / tw);
        [tx * tile, ty * tile, ((tx + 1) * tile).min(w), ((ty + 1) * tile).min(h)]
    };
    let missing_tiles: Vec<[u32; 4]> = tiles
        .iter()
        .enumerate()
        .filter(|(_, c)| c[0] >= min_ink && c[1] * 2 >= c[0])
        .map(|(t, _)| rect(t))
        .collect();
    let extra_tiles: Vec<[u32; 4]> = tiles
        .iter()
        .enumerate()
        .filter(|(_, c)| c[2] >= min_ink && c[3] * 2 >= c[2])
        .map(|(t, _)| rect(t))
        .collect();
    let recall = if reference_ink == 0 { 1.0 } else { covered as f32 / reference_ink as f32 };
    let precision = if screen_ink == 0 { 1.0 } else { matched_screen as f32 / screen_ink as f32 };
    let verdict = if reference_ink < 60 {
        Verdict::Inconclusive
    } else if screen_ink * 20 < reference_ink {
        Verdict::Blank
    // Two small patches with nearly every line present were a shadow's edge and empty space
        // (22.12, 98-99 % of the lines found).
    } else if recall < 0.80 || missing_tiles.len() >= 4 || (missing_tiles.len() >= 2 && recall < 0.975) {
        Verdict::Missing
    } else if extra_tiles.len() >= 3 || precision < 0.60 {
        Verdict::Extra
    } else {
        Verdict::Match
    };
    Comparison { verdict, reference_ink, screen_ink, recall, precision, shift: (dx, dy), missing_tiles, extra_tiles }
}

/// The screen crop with missing tiles outlined in red and extra tiles in orange.
pub fn annotate(screen: &RgbImage, result: &Comparison) -> RgbImage {
    let mut out = screen.clone();
    let mut outline = |r: &[u32; 4], color: Rgb<u8>| {
        let (w, h) = out.dimensions();
        for x in r[0]..r[2].min(w) {
            for y in [r[1], r[3].saturating_sub(1)] {
                if y < h {
                    out.put_pixel(x, y, color);
                }
            }
        }
        for y in r[1]..r[3].min(h) {
            for x in [r[0], r[2].saturating_sub(1)] {
                if x < w {
                    out.put_pixel(x, y, color);
                }
            }
        }
    };
    for r in &result.missing_tiles {
        outline(r, Rgb([230, 30, 30]));
    }
    for r in &result.extra_tiles {
        outline(r, Rgb([240, 140, 0]));
    }
    out
}

/// Ink inside one rectangle of an image: used to tell whether a control shows anything.
pub fn region_ink(image: &RgbImage, rect: [u32; 4]) -> (u32, u32) {
    let (w, h) = image.dimensions();
    let [l, t, r, b] = [rect[0].min(w), rect[1].min(h), rect[2].min(w), rect[3].min(h)];
    if r <= l || b <= t {
        return (0, 0);
    }
    // The most common colour is the control's background; ink is what differs from it clearly.
    let mut counts = std::collections::HashMap::new();
    for y in t..b {
        for x in l..r {
            let p = image.get_pixel(x, y).0;
            *counts.entry([p[0] >> 3, p[1] >> 3, p[2] >> 3]).or_insert(0u32) += 1;
        }
    }
    let ground = counts.into_iter().max_by_key(|(_, n)| *n).map(|(c, _)| c).unwrap();
    let ground = [ground[0] << 3 | 4, ground[1] << 3 | 4, ground[2] << 3 | 4];
    let mut ink = 0;
    for y in t..b {
        for x in l..r {
            let p = image.get_pixel(x, y).0;
            if (0..3).map(|c| p[c].abs_diff(ground[c])).max().unwrap() > 48 {
                ink += 1;
            }
        }
    }
    (ink, (r - l) * (b - t))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn canvas(w: u32, h: u32, gradient: bool) -> RgbImage {
        RgbImage::from_fn(w, h, |_, y| {
            if gradient {
                let v = 170 + (y * 70 / h) as u8;
                Rgb([v, v, v.saturating_add(10)])
            } else {
                Rgb([255, 255, 255])
            }
        })
    }

    fn line(img: &mut RgbImage, x0: u32, y0: u32, x1: u32, y1: u32, color: Rgb<u8>) {
        let steps = (x1.abs_diff(x0)).max(y1.abs_diff(y0)).max(1);
        for i in 0..=steps {
            let x = x0 as i64 + (x1 as i64 - x0 as i64) * i as i64 / steps as i64;
            let y = y0 as i64 + (y1 as i64 - y0 as i64) * i as i64 / steps as i64;
            img.put_pixel(x as u32, y as u32, color);
            img.put_pixel(x as u32 + 1, y as u32, color);
        }
    }

    fn sketch(img: &mut RgbImage, dx: u32, skip_circle: bool) {
        let blue = Rgb([20, 40, 200]);
        line(img, 60 + dx, 80, 260 + dx, 80, blue);
        line(img, 260 + dx, 80, 260 + dx, 200, blue);
        line(img, 260 + dx, 200, 60 + dx, 200, blue);
        line(img, 60 + dx, 200, 60 + dx, 80, blue);
        if !skip_circle {
            for a in 0..360 {
                let t = a as f32 * std::f32::consts::PI / 180.0;
                let (x, y) = (330.0 + dx as f32 + 30.0 * t.cos(), 140.0 + 30.0 * t.sin());
                img.put_pixel(x as u32, y as u32, Rgb([0, 0, 0]));
            }
        }
    }

    #[test]
    fn same_drawing_on_different_backgrounds_with_a_small_offset_matches() {
        let mut reference = canvas(400, 300, false);
        sketch(&mut reference, 0, false);
        let mut screen = canvas(400, 300, true);
        sketch(&mut screen, 2, false);
        let result = compare(&reference, &screen, &Options::default());
        assert_eq!(result.verdict, Verdict::Match, "{result:?}");
        assert!((1..=3).contains(&result.shift.0), "{:?}", result.shift);
        assert!(result.recall > 0.95);
    }

    #[test]
    fn a_missing_circle_is_found_where_it_should_be() {
        let mut reference = canvas(400, 300, false);
        sketch(&mut reference, 0, false);
        let mut screen = canvas(400, 300, true);
        sketch(&mut screen, 0, true);
        let result = compare(&reference, &screen, &Options::default());
        assert_eq!(result.verdict, Verdict::Missing, "{result:?}");
        assert!(result.missing_tiles.iter().all(|t| t[0] >= 280 && t[2] <= 384), "{:?}", result.missing_tiles);
        let marked = annotate(&screen, &result);
        assert_eq!(marked.dimensions(), screen.dimensions());
    }

    #[test]
    fn empty_screen_is_blank_and_empty_reference_is_inconclusive() {
        let mut reference = canvas(400, 300, false);
        sketch(&mut reference, 0, false);
        let blank = canvas(400, 300, true);
        assert_eq!(compare(&reference, &blank, &Options::default()).verdict, Verdict::Blank);
        let empty = canvas(400, 300, false);
        assert_eq!(compare(&empty, &blank, &Options::default()).verdict, Verdict::Inconclusive);
    }

    #[test]
    fn garbage_on_screen_is_extra() {
        let mut reference = canvas(400, 300, false);
        sketch(&mut reference, 0, false);
        let mut screen = canvas(400, 300, true);
        sketch(&mut screen, 0, false);
        for k in 0..12 {
            line(&mut screen, 80 + k * 8, 220, 80 + k * 8, 290, Rgb([250, 0, 250]));
        }
        assert_eq!(compare(&reference, &screen, &Options::default()).verdict, Verdict::Extra);
    }

    #[test]
    fn region_ink_tells_text_from_an_empty_control() {
        let mut img = canvas(100, 40, false);
        assert_eq!(region_ink(&img, [0, 0, 100, 40]).0, 0);
        line(&mut img, 10, 20, 60, 20, Rgb([0, 0, 0]));
        assert!(region_ink(&img, [0, 0, 100, 40]).0 > 50);
        assert_eq!(region_ink(&img, [50, 50, 10, 10]), (0, 0));
    }
}
