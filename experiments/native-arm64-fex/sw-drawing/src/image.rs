//! Just enough PNG for the pictures SOLIDWORKS stores: 8 bits a channel, not interlaced.

use crate::model::Image;
use miniz_oxide::inflate::decompress_to_vec_zlib_with_limit;

pub fn png(data: &[u8]) -> Option<Image> {
    let mut at = 8;
    if !data.starts_with(b"\x89PNG\r\n\x1a\n") {
        return None;
    }
    let (mut width, mut height, mut channels) = (0usize, 0usize, 0usize);
    let mut packed = Vec::new();
    let mut palette: &[u8] = &[];
    while let Some(head) = data.get(at..at + 8) {
        let len = u32::from_be_bytes(head[..4].try_into().ok()?) as usize;
        let body = data.get(at + 8..(at + 8).checked_add(len)?)?;
        match &head[4..8] {
            b"IHDR" if len == 13 => {
                width = u32::from_be_bytes(body[..4].try_into().ok()?) as usize;
                height = u32::from_be_bytes(body[4..8].try_into().ok()?) as usize;
                channels = match body[9] {
                    0 | 3 => 1,
                    2 => 3,
                    4 => 2,
                    6 => 4,
                    _ => return None,
                };
                if body[8] != 8
                    || body[12] != 0
                    || width == 0
                    || height == 0
                    || width.checked_mul(height)? > 100_000_000
                {
                    return None;
                }
            }
            b"PLTE" => palette = body,
            b"IDAT" => packed.extend_from_slice(body),
            b"IEND" => break,
            _ => {}
        }
        at += 12 + len;
    }
    if channels == 0 {
        return None;
    }
    let row = width * channels;
    let raw = decompress_to_vec_zlib_with_limit(&packed, (row + 1) * height).ok()?;
    if raw.len() != (row + 1) * height {
        return None;
    }
    let mut pixels = vec![0u8; row * height];
    for (y, line) in raw.chunks_exact(row + 1).enumerate() {
        let (before, rest) = pixels.split_at_mut(y * row);
        let up = if y > 0 { &before[(y - 1) * row..] } else { &[] };
        unfilter(line[0], &line[1..], up, &mut rest[..row], channels)?;
    }
    let mut rgb = Vec::with_capacity(width * height * 3);
    let mut alpha = Vec::new();
    for p in pixels.chunks_exact(channels) {
        match channels {
            1 if !palette.is_empty() => {
                let i = p[0] as usize * 3;
                rgb.extend_from_slice(palette.get(i..i + 3)?);
            }
            1 | 2 => rgb.extend_from_slice(&[p[0]; 3]),
            _ => rgb.extend_from_slice(&p[..3]),
        }
        if channels == 2 || channels == 4 {
            alpha.push(p[channels - 1]);
        }
    }
    let alpha = alpha.iter().any(|&a| a != 255).then_some(alpha);
    Some(Image {
        at: [0.0; 2],
        width_mm: 0.0,
        height_mm: 0.0,
        width: width as u32,
        height: height as u32,
        rgb,
        alpha,
    })
}

fn unfilter(kind: u8, line: &[u8], up: &[u8], out: &mut [u8], step: usize) -> Option<()> {
    for i in 0..line.len() {
        let a = if i >= step { out[i - step] } else { 0 };
        let b = up.get(i).copied().unwrap_or(0);
        let c = if i >= step {
            up.get(i - step).copied().unwrap_or(0)
        } else {
            0
        };
        let guess = match kind {
            0 => 0,
            1 => a,
            2 => b,
            3 => ((u16::from(a) + u16::from(b)) / 2) as u8,
            4 => {
                let p = i32::from(a) + i32::from(b) - i32::from(c);
                let (pa, pb, pc) = (
                    (p - i32::from(a)).abs(),
                    (p - i32::from(b)).abs(),
                    (p - i32::from(c)).abs(),
                );
                if pa <= pb && pa <= pc {
                    a
                } else if pb <= pc {
                    b
                } else {
                    c
                }
            }
            _ => return None,
        };
        out[i] = line[i].wrapping_add(guess);
    }
    Some(())
}
