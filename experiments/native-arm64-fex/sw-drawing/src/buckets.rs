//! `Contents/VBLists`: the edges of every placed view, already projected and with hidden parts split off.
//!
//! One `uiViewBucket_c` per placed view, in the order of the views in the display lists, each with 16 groups of
//! curves. The coordinates are those of the model, or of the view itself for sections and details.

use crate::reader::{Reader, Res, P3};

pub const VISIBLE_OUTLINE: usize = 1;
pub const HIDDEN_OUTLINE: usize = 2;
pub const VISIBLE_EDGE: usize = 3;
pub const HIDDEN_EDGE: usize = 4;
pub const HATCH: usize = 5;
pub const DETAIL_BORDER: usize = 6;
pub const VISIBLE_TANGENT: usize = 7;
pub const HIDDEN_TANGENT: usize = 8;
pub const VISIBLE_EXPLODE: usize = 9;
pub const HIDDEN_EXPLODE: usize = 10;
pub const GROUPS: usize = 16;

#[derive(Debug, Clone, Copy)]
pub struct Circle {
    pub center: P3,
    pub start: P3,
    pub end: P3,
    pub normal: P3,
}

#[derive(Debug)]
pub struct Curve {
    pub points: Vec<P3>,
    pub circle: Option<Circle>,
}

#[derive(Debug)]
pub struct Bucket {
    /// The z axis of the model as seen in the view; tells which coordinates the points are in.
    pub direction: P3,
    pub groups: [Vec<Curve>; GROUPS],
    /// How many components the view shows.
    pub components: usize,
}

pub fn parse(data: &[u8]) -> Res<Vec<Bucket>> {
    let mut r = Reader::at(data, 0);
    let count = r.u32()?;
    let count = r.count(count, 2, "too many views")?;
    let mut out = Vec::new();
    if count == 0 {
        return Ok(out);
    }
    if r.class_tag()? != Some(b"uiViewBucket_c") {
        return r.bad("no view edges");
    }
    out.push(bucket(&mut r)?);
    // Between two buckets lie data of components whose size is not known, so the next one is found by its class
    // reference (always 0x8001, the first class of the stream) and its fixed head.
    while out.len() < count {
        let Some(next) = next_bucket(data, r.pos) else {
            break;
        };
        r.pos = next;
        out.push(bucket(&mut r)?);
    }
    Ok(out)
}

fn next_bucket(data: &[u8], from: usize) -> Option<usize> {
    let mut at = from;
    // Component data are short; the shaded bodies behind the last bucket can be many megabytes.
    let end = data.len().min(from.saturating_add(1 << 20));
    while let Some(i) = data
        .get(at..end)?
        .windows(2)
        .position(|w| w == [0x01, 0x80])
    {
        let head = at + i + 2;
        at += i + 1;
        let mut r = Reader::at(data, head);
        let Ok(d) = r.point() else { continue };
        if ((d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) - 1.0).abs() > 1e-6 {
            continue;
        }
        let ok = r.u32().is_ok_and(|v| v < 16)
            && r.u32().is_ok_and(|v| v == 0)
            && r.f64().is_ok_and(|v| v > 0.0 && v < 1e6);
        if ok {
            return Some(head);
        }
    }
    None
}

fn bucket(r: &mut Reader) -> Res<Bucket> {
    let direction = r.point()?;
    r.skip(8 + 8 + 4)?;
    let mut groups: [Vec<Curve>; GROUPS] = Default::default();
    for group in &mut groups {
        let count = r.u32()?;
        for _ in 0..r.count(count, 60, "too many curves")? {
            group.push(curve(r)?);
        }
    }
    let components = usize::from(r.u16()?);
    Ok(Bucket {
        direction,
        groups,
        components,
    })
}

fn curve(r: &mut Reader) -> Res<Curve> {
    r.skip(8)?;
    let flags = r.u32()?;
    if flags & 0x300 == 0 || flags & !0x3ff != 0 {
        return r.bad("unknown curve");
    }
    let count = r.u32()?;
    let points = r.points(count)?;
    r.u8()?;
    let mut circle = None;
    let kind = r.u32()?;
    if kind != 0 {
        let count = r.u32()?;
        let count = r.count(count, 8, "too many curve values")?;
        let end = r.pos + 8 * count;
        if kind == 1 && count == 12 {
            circle = Some(Circle {
                center: r.point()?,
                start: r.point()?,
                end: r.point()?,
                normal: r.point()?,
            });
        }
        r.pos = end;
    }
    r.skip(20)?;
    if flags & 0x20 != 0 {
        r.skip(83)?;
    }
    r.skip(32)?;
    Ok(Curve { points, circle })
}
