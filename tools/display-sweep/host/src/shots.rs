//! Pictures for a person or a model to look over: one compact JPEG of every distinct window the
//! walk opened (shots/), and contact sheets of nine with the command written on each (sheets/).
//! The checks of the report catch blank controls; colour, shifts and crooked drawing need eyes.

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use image::imageops::FilterType;
use image::{Rgb, RgbImage};
use serde::{Deserialize, Serialize};

const LONG_SIDE: u32 = 1600;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Shot {
    pub file: String,
    pub seq: u32,
    pub context: String,
    pub command: String,
    pub title: String,
    pub width: u32,
    pub height: u32,
    pub bytes: u64,
    /// Hash of the pixels: the same picture is stored once, every command that showed it points
    /// to that one file.
    pub key: String,
    /// This entry wrote the file (false: it reuses an earlier one).
    #[serde(default)]
    pub new: bool,
    /// "window" (what the command opened) or "main" (the main window after a command with none).
    #[serde(default)]
    pub what: String,
}

pub struct Shots {
    dir: PathBuf,
    seen: std::collections::HashMap<String, String>,
    bytes: u64,
    limit: u64,
    pub skipped_for_space: u32,
}

#[cfg(test)]
/// 64-bit difference hash of a picture: rows of 9 grey samples, one bit per neighbour pair.
pub fn dhash(image: &RgbImage) -> u64 {
    let small = image::imageops::resize(&image::DynamicImage::ImageRgb8(image.clone()).to_luma8(), 9, 8, FilterType::Triangle);
    let mut hash = 0u64;
    for y in 0..8 {
        for x in 0..8 {
            hash = (hash << 1) | (small.get_pixel(x, y)[0] > small.get_pixel(x + 1, y)[0]) as u64;
        }
    }
    hash
}

/// The key a picture is stored under: a hash of every pixel, so a dialog with its captions and
/// the same dialog without them are two pictures (the difference hash cannot tell them apart).
pub fn picture_key(image: &RgbImage) -> String {
    use std::hash::{Hash, Hasher};
    let mut hasher = std::hash::DefaultHasher::new();
    image.dimensions().hash(&mut hasher);
    image.as_raw().hash(&mut hasher);
    format!("{:016x}", hasher.finish())
}

fn safe(text: &str) -> String {
    text.chars().map(|c| if c.is_ascii_alphanumeric() { c } else { '_' }).take(48).collect()
}

impl Shots {
    pub fn open(run: &Path, limit_mb: u64) -> Shots {
        let dir = run.join("shots");
        let _ = fs::create_dir_all(&dir);
        let mut shots = Shots { dir, seen: Default::default(), bytes: 0, limit: limit_mb * 1024 * 1024, skipped_for_space: 0 };
        for shot in load(run) {
            shots.bytes += shot.bytes;
            shots.seen.entry(shot.key).or_insert(shot.file);
        }
        shots
    }

    /// Record the picture for this command: a new file when nobody showed the same picture
    /// before, else a pointer to the earlier file. Near the space limit pictures get a little
    /// coarser instead of being dropped; only a full space drops them.
    pub fn add(&mut self, png: &Path, seq: u32, context: &str, command: &str, title: &str, what: &str) -> Option<Shot> {
        let image = image::open(png).ok()?.to_rgb8();
        let key = picture_key(&image);
        let mut shot = Shot {
            file: String::new(),
            seq,
            context: context.into(),
            command: command.into(),
            title: title.into(),
            width: 0,
            height: 0,
            bytes: 0,
            key: key.clone(),
            new: false,
            what: what.into(),
        };
        if let Some(file) = self.seen.get(&key) {
            shot.file = file.clone();
        } else {
            if self.bytes >= self.limit {
                self.skipped_for_space += 1;
                return None;
            }
            let used = self.bytes as f64 / self.limit.max(1) as f64;
            // Lossless WebP at full size: no artefacts around text, every pixel as macOS showed
            // it. Near the space limit JPEG takes over, first at full size, at the very end smaller.
            let (w, h) = image.dimensions();
            let (image, extension, quality) = if used < 0.9 {
                (image, "webp", 0)
            } else if used < 0.97 {
                (image, "jpg", 85)
            } else if w.max(h) > LONG_SIDE {
                let k = LONG_SIDE as f64 / w.max(h) as f64;
                (image::imageops::resize(&image, ((w as f64 * k) as u32).max(1), ((h as f64 * k) as u32).max(1), FilterType::Triangle), "jpg", 75)
            } else {
                (image, "jpg", 75)
            };
            let name = format!("{seq:04}-{context}-{}.{extension}", safe(command.trim_start_matches("swCommands_")));
            let mut out = Vec::new();
            if extension == "webp" {
                image::codecs::webp::WebPEncoder::new_lossless(&mut out).encode(image.as_raw(), image.width(), image.height(), image::ExtendedColorType::Rgb8).ok()?;
            } else {
                image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, quality).encode_image(&image).ok()?;
            }
            fs::write(self.dir.join(&name), &out).ok()?;
            self.bytes += out.len() as u64;
            shot.file = format!("shots/{name}");
            shot.width = image.width();
            shot.height = image.height();
            shot.bytes = out.len() as u64;
            shot.new = true;
            self.seen.insert(key, shot.file.clone());
        }
        if let Ok(mut index) = fs::OpenOptions::new().create(true).append(true).open(self.dir.join("index.jsonl")) {
            let _ = writeln!(index, "{}", serde_json::to_string(&shot).unwrap_or_default());
        }
        Some(shot)
    }
}

pub fn load(run: &Path) -> Vec<Shot> {
    fs::read_to_string(run.join("shots/index.jsonl"))
        .map(|t| t.lines().filter_map(|l| serde_json::from_str(l).ok()).collect())
        .unwrap_or_default()
}

// A 5x7 bitmap font for captions: digits, Latin capitals and a few signs (rows top to bottom,
// five bits each, the highest bit on the left).
fn glyph(c: char) -> [u8; 7] {
    match c.to_ascii_uppercase() {
        '0' => [14, 17, 19, 21, 25, 17, 14],
        '1' => [4, 12, 4, 4, 4, 4, 14],
        '2' => [14, 17, 1, 2, 4, 8, 31],
        '3' => [30, 1, 1, 14, 1, 1, 30],
        '4' => [2, 6, 10, 18, 31, 2, 2],
        '5' => [31, 16, 30, 1, 1, 17, 14],
        '6' => [6, 8, 16, 30, 17, 17, 14],
        '7' => [31, 1, 2, 4, 8, 8, 8],
        '8' => [14, 17, 17, 14, 17, 17, 14],
        '9' => [14, 17, 17, 15, 1, 2, 12],
        'A' => [14, 17, 17, 31, 17, 17, 17],
        'B' => [30, 17, 17, 30, 17, 17, 30],
        'C' => [14, 17, 16, 16, 16, 17, 14],
        'D' => [30, 17, 17, 17, 17, 17, 30],
        'E' => [31, 16, 16, 30, 16, 16, 31],
        'F' => [31, 16, 16, 30, 16, 16, 16],
        'G' => [14, 17, 16, 23, 17, 17, 15],
        'H' => [17, 17, 17, 31, 17, 17, 17],
        'I' => [14, 4, 4, 4, 4, 4, 14],
        'J' => [7, 2, 2, 2, 2, 18, 12],
        'K' => [17, 18, 20, 24, 20, 18, 17],
        'L' => [16, 16, 16, 16, 16, 16, 31],
        'M' => [17, 27, 21, 21, 17, 17, 17],
        'N' => [17, 17, 25, 21, 19, 17, 17],
        'O' => [14, 17, 17, 17, 17, 17, 14],
        'P' => [30, 17, 17, 30, 16, 16, 16],
        'Q' => [14, 17, 17, 17, 21, 18, 13],
        'R' => [30, 17, 17, 30, 20, 18, 17],
        'S' => [15, 16, 16, 14, 1, 1, 30],
        'T' => [31, 4, 4, 4, 4, 4, 4],
        'U' => [17, 17, 17, 17, 17, 17, 14],
        'V' => [17, 17, 17, 17, 17, 10, 4],
        'W' => [17, 17, 17, 21, 21, 21, 10],
        'X' => [17, 17, 10, 4, 10, 17, 17],
        'Y' => [17, 17, 10, 4, 4, 4, 4],
        'Z' => [31, 1, 2, 4, 8, 16, 31],
        '_' => [0, 0, 0, 0, 0, 0, 31],
        '-' => [0, 0, 0, 31, 0, 0, 0],
        '/' => [1, 1, 2, 4, 8, 16, 16],
        '.' => [0, 0, 0, 0, 0, 12, 12],
        ':' => [0, 12, 12, 0, 12, 12, 0],
        '#' => [10, 10, 31, 10, 31, 10, 10],
        ' ' => [0; 7],
        _ => [31, 17, 17, 17, 17, 17, 31],
    }
}

/// Write `text` at (x, y), each font pixel drawn as `size`×`size` pixels.
pub fn write(image: &mut RgbImage, x: u32, y: u32, text: &str, size: u32, colour: Rgb<u8>) {
    for (i, c) in text.chars().enumerate() {
        let rows = glyph(c);
        for (row, bits) in rows.iter().enumerate() {
            for col in 0..5u32 {
                if bits & (16 >> col) != 0 {
                    for dy in 0..size {
                        for dx in 0..size {
                            let (px, py) = (x + (i as u32 * 6 + col) * size + dx, y + row as u32 * size + dy);
                            if px < image.width() && py < image.height() {
                                image.put_pixel(px, py, colour);
                            }
                        }
                    }
                }
            }
        }
    }
}

/// Contact sheets of four shots (2×2), large enough to read the text of a dialog, with
/// "#seq context/command" on each tile.
pub fn sheets(run: &Path) -> Result<usize, String> {
    let all = load(run);
    let mut uses: std::collections::HashMap<&str, usize> = Default::default();
    for s in &all {
        *uses.entry(s.file.as_str()).or_default() += 1;
    }
    let shots: Vec<Shot> = all.iter().filter(|s| s.new).cloned().collect();
    let dir = run.join("sheets");
    let _ = fs::remove_dir_all(&dir);
    if shots.is_empty() {
        return Ok(0);
    }
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    const TILE_W: u32 = 960;
    const TILE_H: u32 = 760;
    const CAPTION: u32 = 26;
    const COLUMNS: u32 = 2;
    let mut written = 0;
    for (n, chunk) in shots.chunks(4).enumerate() {
        let mut sheet = RgbImage::from_pixel(TILE_W * COLUMNS, (TILE_H + CAPTION) * chunk.len().div_ceil(COLUMNS as usize) as u32, Rgb([255, 255, 255]));
        for (i, shot) in chunk.iter().enumerate() {
            let (cx, cy) = ((i as u32 % COLUMNS) * TILE_W, (i as u32 / COLUMNS) * (TILE_H + CAPTION));
            let more = uses.get(shot.file.as_str()).copied().unwrap_or(1).saturating_sub(1);
            let caption = format!(
                "#{} {}/{}{}",
                shot.seq,
                shot.context,
                shot.command.trim_start_matches("swCommands_"),
                if more > 0 { format!(" +{more}") } else { String::new() }
            );
            let caption: String = caption.chars().take(((TILE_W - 8) / 18) as usize).collect();
            write(&mut sheet, cx + 4, cy + 4, &caption, 3, Rgb([0, 0, 160]));
            if let Ok(picture) = image::open(run.join(&shot.file)) {
                let picture = picture.to_rgb8();
                let k = ((TILE_W - 8) as f64 / picture.width() as f64).min((TILE_H - 4) as f64 / picture.height() as f64).min(1.0);
                let fitted = image::imageops::resize(&picture, ((picture.width() as f64 * k) as u32).max(1), ((picture.height() as f64 * k) as u32).max(1), FilterType::Triangle);
                image::imageops::overlay(&mut sheet, &fitted, (cx + 4) as i64, (cy + CAPTION) as i64);
            }
        }
        let mut out = Vec::new();
        image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, 85).encode_image(&sheet).map_err(|e| e.to_string())?;
        fs::write(dir.join(format!("sheet-{:03}.jpg", n + 1)), out).map_err(|e| e.to_string())?;
        written += 1;
    }
    let index = serde_json::to_string_pretty(&all).map_err(|e| e.to_string())?;
    fs::write(run.join("shots/index.json"), index + "\n").map_err(|e| e.to_string())?;
    Ok(written)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn picture(seed: u8) -> RgbImage {
        // Blocks of pseudo-random grey, different for each seed, so the fingerprints differ.
        let level = |bx: u32, by: u32| -> u8 {
            // splitmix64
            let mut z = ((seed as u64) << 32 | (by as u64) << 16 | bx as u64).wrapping_add(0x9e37_79b9_7f4a_7c15);
            z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
            z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
            ((z ^ (z >> 31)) >> 56) as u8
        };
        RgbImage::from_fn(1600, 900, |x, y| {
            let g = level(x / 180, y / 115);
            Rgb([g, g, g])
        })
    }

    #[test]
    fn shots_are_compact_kept_once_and_laid_out_on_sheets() {
        let run = std::env::temp_dir().join(format!("display-sweep-shots-{}", std::process::id()));
        let _ = fs::remove_dir_all(&run);
        fs::create_dir_all(run.join("captures")).unwrap();
        let png = run.join("captures/0001.png");
        picture(3).save(&png).unwrap();
        let mut shots = Shots::open(&run, 1000);
        let shot = shots.add(&png, 1, "part", "swCommands_Fillet", "Fillet", "window").unwrap();
        assert_eq!((shot.width, shot.height, shot.new), (1600, 900, true));
        assert!(shot.file.ends_with(".webp") && shot.bytes < 600_000, "{} {}", shot.file, shot.bytes);
        // Lossless: read back pixel for pixel.
        assert_eq!(image::open(run.join(&shot.file)).unwrap().to_rgb8(), picture(3));
        // The same picture again: recorded for the command, stored once, also after a restart.
        let twice = shots.add(&png, 2, "part", "swCommands_Fillet", "Fillet", "window").unwrap();
        assert!(!twice.new && twice.file == shot.file && twice.bytes == 0);
        let mut again = Shots::open(&run, 1000);
        assert!(!again.add(&png, 3, "part", "swCommands_Chamfer", "", "main").unwrap().new);
        for seq in 4..14u32 {
            let other = run.join(format!("captures/{seq:04}.png"));
            picture(seq as u8 * 7).save(&other).unwrap();
            again.add(&other, seq, "part", &format!("swCommands_Cmd{seq}"), &format!("Window {seq}"), "window");
        }
        let index = load(&run);
        assert_eq!(index.len(), 13);
        assert_eq!(index.iter().filter(|s| s.new).count(), 11);
        assert_eq!(sheets(&run).unwrap(), 3);
        let sheet = fs::metadata(run.join("sheets/sheet-001.jpg")).unwrap().len();
        assert!(sheet < 1_500_000, "{sheet}");
        assert!(run.join("shots/index.json").is_file());
        // No space left: nothing more is written.
        let mut full = Shots::open(&run, 0);
        let last = run.join("captures/0099.png");
        picture(99).save(&last).unwrap();
        assert!(full.add(&last, 99, "part", "x", "New", "window").is_none() && full.skipped_for_space == 1);
        let _ = fs::remove_dir_all(&run);
    }

    #[test]
    fn captions_draw_ink() {
        let mut image = RgbImage::from_pixel(200, 20, Rgb([255, 255, 255]));
        write(&mut image, 2, 2, "#12 PART/FILLET", 1, Rgb([0, 0, 0]));
        assert!(image.pixels().filter(|p| p[0] == 0).count() > 50);
    }
}
