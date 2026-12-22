//! Turns the parsed lists into sheets ready to draw.

use crate::buckets::{self, Bucket, Circle, Curve};
use crate::container::Container;
use crate::image;
use crate::lists::{self, Font, LineFont, Lists, Record, Style, View};
use crate::model::{Document, Item, Path, Segment, Sheet, Stroke, Text, P2};
use crate::reader::{Reader, Res, P3};
use crate::Error;
use std::collections::HashMap;

/// The line weights of SOLIDWORKS as it ships, millimetres, by index.
const WEIGHTS: [f64; 8] = [0.18, 0.25, 0.35, 0.5, 0.7, 1.0, 1.4, 2.0];
/// "A length/space of '1.0' is equivalent to .2 inches", says the line style file.
const PATTERN_UNIT: f64 = 5.08;
const POINT: f64 = 25.4 / 72.0;

pub fn document(
    lists: &Lists,
    edges: &[Bucket],
    file: &Container,
    max_sheets: usize,
) -> Result<Document, Error> {
    if lists.sheets.is_empty() {
        return Err(Error::NoData("no sheets"));
    }
    let edges = by_view(lists, edges)
        .ok_or_else(|| Error::Unknown("the views and their edges do not match".into()))?;
    let mut out = Document::default();
    let wanted = if max_sheets == 0 {
        lists.sheets.len()
    } else {
        max_sheets.min(lists.sheets.len())
    };
    let mut pictures = pictures(file, &mut out.skipped);
    let owners = Owners::new(file, lists);
    for (index, sheet) in lists.sheets.iter().take(wanted).enumerate() {
        let (width_mm, height_mm) = (sheet.width * 1000.0, sheet.height * 1000.0);
        if !(1.0..20_000.0).contains(&width_mm) || !(1.0..20_000.0).contains(&height_mm) {
            return Err(Error::Unknown("impossible sheet size".into()));
        }
        let mut items = Vec::new();
        while let Some(i) = pictures
            .iter()
            .position(|(owner, _)| owners.on_sheet(owner, &sheet.name))
        {
            items.push(Item::Image(pictures.swap_remove(i).1));
        }
        let mut pen = Pen {
            lists,
            items: &mut items,
            lines: HashMap::new(),
            skipped: &mut out.skipped,
        };
        pen.records(&sheet.records);
        for (view, buckets) in lists.views.iter().filter(|v| v.placed).zip(&edges) {
            if view.sheet == index {
                pen.records(&view.details);
                for bucket in *buckets {
                    pen.edges(view, bucket);
                }
                pen.records(&view.notes);
            }
        }
        out.sheets.push(Sheet {
            name: sheet.name.clone(),
            width_mm,
            height_mm,
            items,
        });
    }
    if wanted == lists.sheets.len() {
        out.skipped += pictures.len() as u32;
    }
    Ok(out)
}

/// The edges of every view on a sheet: one bucket, or for a broken view an empty one and those of its pieces.
fn by_view<'a>(lists: &Lists, mut edges: &'a [Bucket]) -> Option<Vec<&'a [Bucket]>> {
    let mut out = Vec::new();
    for view in lists.views.iter().filter(|v| v.placed) {
        let empty = edges.first()?.groups.iter().all(Vec::is_empty);
        let own = if empty { 1 + view.pieces } else { 1 };
        let (these, rest) = edges.split_at_checked(own)?;
        out.push(these);
        edges = rest;
    }
    Some(out)
}

struct Pen<'a> {
    lists: &'a Lists,
    items: &'a mut Vec<Item>,
    /// The width of the lines drawn so far, by their ends in micrometres.
    lines: HashMap<[[i64; 3]; 2], f64>,
    skipped: &'a mut u32,
}

fn flat(p: P3) -> P2 {
    [p[0] * 1000.0, p[1] * 1000.0]
}

fn rgb(color: u32) -> [u8; 3] {
    let [r, g, b, _] = color.to_le_bytes();
    [r, g, b]
}

impl Pen<'_> {
    fn stroke(&self, pattern: &str, weight: usize, width: f32) -> Stroke {
        let width_mm = if width > 0.0 {
            f64::from(width) * 1000.0
        } else {
            WEIGHTS.get(weight).copied().unwrap_or(WEIGHTS[0])
        };
        let lengths = self
            .lists
            .patterns
            .get(pattern)
            .map(Vec::as_slice)
            .unwrap_or(&[]);
        // A pattern that is not dash, gap, dash, gap… is drawn solid.
        let regular = lengths.len().is_multiple_of(2)
            && lengths
                .iter()
                .enumerate()
                .all(|(i, v)| if i % 2 == 0 { *v >= 0.0 } else { *v < 0.0 });
        let dash_mm = if regular {
            lengths.iter().map(|v| v.abs() * PATTERN_UNIT).collect()
        } else {
            Vec::new()
        };
        Stroke { width_mm, dash_mm }
    }

    fn records(&mut self, records: &[Record]) {
        let mut style = Style {
            color: 0,
            weight: 0,
            width: -1.0,
            layer: -1,
            pattern: "CONTINUOUS".into(),
        };
        let mut font = Font {
            height: 0.0035,
            points: 0,
            flags: 0,
            face: "Century Gothic".into(),
            width_factor: 1.0,
        };
        self.run(records, &mut style, &mut font);
    }

    fn run(&mut self, records: &[Record], style: &mut Style, font: &mut Font) {
        // Inside a table that is not shown on the sheet.
        let mut hidden = false;
        let mut printed = true;
        for record in records {
            match record {
                Record::Table { shown } => hidden = !shown,
                Record::TableEnd => hidden = false,
                Record::State { printed: p } => printed = *p,
                Record::Style(s) => {
                    *style = s.clone();
                    printed = true;
                }
                Record::Font(f) => *font = f.clone(),
                Record::Other => {}
                Record::Unknown => *self.skipped += 1,
                _ if hidden || !printed || self.lists.hidden_layers.contains(&style.layer) => {}
                Record::Text(t) => {
                    if t.text.trim().is_empty() {
                        continue;
                    }
                    // The height is three quarters of the em square; a negative one means a size in points.
                    let size_mm = if font.height > 0.0 {
                        font.height * 1000.0 / 0.75
                    } else {
                        f64::from(font.points) * POINT
                    };
                    if font.flags & 2 != 0 {
                        self.underline(t, size_mm, style.color);
                    }
                    self.items.push(Item::Text(Text {
                        text: t.text.clone(),
                        face: font.face.clone(),
                        bold: font.flags & 8 != 0,
                        italic: font.flags & 1 != 0,
                        at: flat(t.at),
                        angle: t.angle,
                        size_mm,
                        advances_mm: t.advances.iter().map(|v| f64::from(*v) * 1000.0).collect(),
                        color: rgb(style.color),
                    }));
                }
                Record::Symbol(parts) => self.run(parts, style, font),
                Record::Polygon(points) => {
                    if let Some(segments) = open(points.iter().map(|p| flat(*p))) {
                        self.items.push(Item::Path(Path {
                            segments,
                            stroke: None,
                            color: rgb(style.color),
                        }));
                    }
                }
                Record::Line(a, b) => {
                    if self.uncovered(style, *a, *b) {
                        self.line(
                            style,
                            vec![Segment::Move(flat(*a)), Segment::Line(flat(*b))],
                        );
                    }
                }
                Record::Polyline(points) => {
                    if let Some(segments) = open(points.iter().map(|p| flat(*p))) {
                        self.line(style, segments);
                    }
                }
                Record::Ellipse {
                    start,
                    end,
                    center,
                    normal,
                    axis,
                    radii,
                } => match ellipse([*start, *end, *center, *normal, *axis], *radii) {
                    Some(segments) => self.line(style, segments),
                    None => *self.skipped += 1,
                },
                Record::Arc {
                    start,
                    end,
                    center,
                    normal,
                } => {
                    let circle = Circle {
                        center: *center,
                        start: *start,
                        end: *end,
                        normal: *normal,
                    };
                    match arc(&circle, flat) {
                        Some(segments) => self.line(style, segments),
                        None => *self.skipped += 1,
                    }
                }
            }
        }
    }

    /// SOLIDWORKS shows the first of two lines on the very same place: the frame of a sheet format, not the grey
    /// border drawn along it later.
    fn uncovered(&mut self, style: &Style, a: P3, b: P3) -> bool {
        let key = |p: P3| p.map(|v| (v * 1e6).round() as i64);
        let ends = [key(a).min(key(b)), key(a).max(key(b))];
        let width = self
            .stroke("", usize::from(style.weight), style.width)
            .width_mm;
        let widest = self.lines.entry(ends).or_insert(0.0);
        let uncovered = width > *widest;
        *widest = widest.max(width);
        uncovered
    }

    fn underline(&mut self, text: &lists::Text, size_mm: f64, color: u32) {
        let length: f64 = text.advances.iter().map(|v| f64::from(*v) * 1000.0).sum();
        let (sin, cos) = text.angle.sin_cos();
        let [x, y] = flat(text.at);
        // A tenth of the em square under the baseline, which is about a quarter above the corner of the text.
        let up = 0.13 * size_mm;
        let start = [x - sin * up, y + cos * up];
        let end = [start[0] + cos * length, start[1] + sin * length];
        self.items.push(Item::Path(Path {
            segments: vec![Segment::Move(start), Segment::Line(end)],
            stroke: Some(Stroke {
                width_mm: 0.05 * size_mm,
                dash_mm: Vec::new(),
            }),
            color: rgb(color),
        }));
    }

    fn line(&mut self, style: &Style, segments: Vec<Segment>) {
        let stroke = self.stroke(&style.pattern, usize::from(style.weight), style.width);
        self.items.push(Item::Path(Path {
            segments,
            stroke: Some(stroke),
            color: rgb(style.color),
        }));
    }

    fn edges(&mut self, view: &View, bucket: &Bucket) {
        let place = Placement::new(view, bucket);
        // The edges of a detail are already cut at its border.
        let clip = view.crop.len() >= 3 && place.model;
        if clip {
            self.items.push(Item::Clip(
                view.crop.iter().map(|p| place.point(*p)).collect(),
            ));
        }
        let hidden = view.display < 2;
        let wireframe = view.display == 0;
        let tangent = if view.tangent_font {
            "TanVisible"
        } else {
            "Visible"
        };
        // Hidden lines first, so that a visible one on the same place covers them.
        let order = [
            (
                buckets::HIDDEN_TANGENT,
                if wireframe { "Visible" } else { "TanHidden" },
                hidden && view.tangents,
            ),
            (
                buckets::HIDDEN_OUTLINE,
                if wireframe { "Visible" } else { "Hidden" },
                hidden && !wireframe,
            ),
            (
                buckets::HIDDEN_EDGE,
                if wireframe { "Visible" } else { "Hidden" },
                hidden,
            ),
            (buckets::VISIBLE_TANGENT, tangent, view.tangents),
            (buckets::VISIBLE_OUTLINE, "Visible", true),
            (buckets::VISIBLE_EDGE, "Visible", true),
            (buckets::HATCH, "Crosshatch", true),
            (buckets::VISIBLE_EXPLODE, "Explodelines", true),
            (buckets::DETAIL_BORDER, "DetailBorder", true),
        ];
        // An alternate position: every component of the view has the same line font.
        let own = view.component_fonts.first().cloned().flatten();
        let own = own.filter(|f| {
            view.component_fonts.len() == bucket.components
                && view.component_fonts.iter().all(|o| o.as_ref() == Some(f))
        });
        for (group, kind, shown) in order {
            if !shown || bucket.groups[group].is_empty() {
                continue;
            }
            let solid = LineFont {
                pattern: "CONTINUOUS".into(),
                weight: 1,
                width: -1.0,
            };
            let font = own
                .as_ref()
                .filter(|_| kind != "Crosshatch")
                .or(self.lists.line_fonts.get(kind))
                .unwrap_or(&solid);
            let stroke = self.stroke(&font.pattern, font.weight as usize, font.width);
            for curve in &bucket.groups[group] {
                let Some(segments) = place.curve(curve) else {
                    continue;
                };
                let (stroke, color) = match &curve.own {
                    None => (stroke.clone(), 0),
                    Some(own) => {
                        let pattern = match own.pattern.as_str() {
                            "" => &font.pattern,
                            own => own,
                        };
                        let (weight, width) = match own.weight {
                            u16::MAX if own.width <= 0.0 => (font.weight as usize, font.width),
                            weight => (usize::from(weight), own.width),
                        };
                        (self.stroke(pattern, weight, width), own.color.unwrap_or(0))
                    }
                };
                self.items.push(Item::Path(Path {
                    segments,
                    stroke: Some(stroke),
                    color: rgb(color),
                }));
            }
        }
        // Shaded sections are stored without their outline: only the hatching is there.
        let bare = |g: usize| bucket.groups[g].is_empty();
        if bare(buckets::VISIBLE_EDGE) && bare(buckets::VISIBLE_OUTLINE) && !bare(buckets::HATCH) {
            *self.skipped += 1;
        }
        *self.skipped += bucket.groups[buckets::HIDDEN_EXPLODE + 1..]
            .iter()
            .map(|g| g.len() as u32)
            .sum::<u32>();
        if clip {
            self.items.push(Item::Restore);
        }
    }
}

/// From the coordinates of a view's edges to the sheet.
struct Placement<'a> {
    view: &'a View,
    /// The points are those of the model. Otherwise they are already turned, scaled and shifted, and only have
    /// to be put on the sheet; so it is with details.
    model: bool,
}

impl<'a> Placement<'a> {
    fn new(view: &'a View, bucket: &Bucket) -> Self {
        let model = Placement { view, model: true };
        let ready = Placement { view, model: false };
        // The bucket says how it sees the model's z axis; when the view sees it differently, the points are ready.
        let r = &view.rotation;
        if (0..3).any(|i| (bucket.direction[i] - r[6 + i]).abs() > 1e-4) {
            return ready;
        }
        if !bucket.groups[buckets::DETAIL_BORDER].is_empty() {
            return ready;
        }
        if bucket.direction[2] > 0.9999 && ready.miss(bucket) < 0.9 * model.miss(bucket) {
            return ready;
        }
        model
    }

    /// How far the edges are from where the view says they are, millimetres.
    fn miss(&self, bucket: &Bucket) -> f64 {
        let (mut low, mut high) = ([f64::MAX; 2], [f64::MIN; 2]);
        for p in bucket.groups.iter().flatten().flat_map(|c| &c.points) {
            let p = self.point(*p);
            for i in 0..2 {
                (low[i], high[i]) = (low[i].min(p[i]), high[i].max(p[i]));
            }
        }
        let b = self.view.bounds.map(|v| v * 1000.0);
        (low[0] - b[0]).abs()
            + (low[1] - b[1]).abs()
            + (high[0] - b[2]).abs()
            + (high[1] - b[3]).abs()
    }

    fn point(&self, p: P3) -> P2 {
        let v = self.view;
        let r = &v.rotation;
        let (x, y) = if self.model {
            let (x, y) = (
                p[0] * r[0] + p[1] * r[3] + p[2] * r[6],
                p[0] * r[1] + p[1] * r[4] + p[2] * r[7],
            );
            (x * v.scale + v.shift[0], y * v.scale + v.shift[1])
        } else {
            (p[0], p[1])
        };
        let [sin, cos] = v.turn;
        [
            (x * cos - y * sin + v.origin[0]) * 1000.0,
            (x * sin + y * cos + v.origin[1]) * 1000.0,
        ]
    }

    fn curve(&self, curve: &Curve) -> Option<Vec<Segment>> {
        let points = &curve.points;
        if let Some(exact) = curve.circle.as_ref().and_then(|c| self.exact(c, points)) {
            return Some(exact);
        }
        open(points.iter().map(|p| self.point(*p)))
    }

    /// The true arc behind a chain of chords, if it runs through the same points.
    fn exact(&self, circle: &Circle, points: &[P3]) -> Option<Vec<Segment>> {
        let (first, last) = (*points.first()?, *points.last()?);
        let radius = distance(circle.center, circle.start);
        let near = |a: P3, b: P3| distance(a, b) <= radius * 1e-3;
        if radius <= 0.0
            || points.len() < 3
            || !points
                .iter()
                .all(|p| (distance(*p, circle.center) - radius).abs() < radius * 1e-3)
        {
            return None;
        }
        // The chords decide the ends and the direction: the stored circle may be the whole one.
        let mid = points[points.len() / 2];
        let mut trial = *circle;
        (trial.start, trial.end) = (first, last);
        for flip in [1.0, -1.0] {
            trial.normal = circle.normal.map(|v| v * flip);
            let sweep = sweep(&trial)?;
            let passes = near(first, last) || angle_to(&trial, mid).is_some_and(|a| a < sweep);
            if passes {
                return arc(&trial, |p| self.point(p));
            }
        }
        None
    }
}

fn open(points: impl Iterator<Item = P2>) -> Option<Vec<Segment>> {
    let mut out: Vec<Segment> = Vec::new();
    for p in points {
        if !p.iter().all(|v| v.is_finite()) {
            return None;
        }
        out.push(if out.is_empty() {
            Segment::Move(p)
        } else {
            Segment::Line(p)
        });
    }
    (out.len() > 1).then_some(out)
}

fn sub(a: P3, b: P3) -> P3 {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}
fn dot(a: P3, b: P3) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
fn cross(a: P3, b: P3) -> P3 {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}
fn distance(a: P3, b: P3) -> f64 {
    let d = sub(a, b);
    dot(d, d).sqrt()
}

/// How far around the circle a point is from its start, 0 to 2π.
fn angle_to(c: &Circle, p: P3) -> Option<f64> {
    let u = sub(c.start, c.center);
    let v = cross(c.normal, u);
    let d = sub(p, c.center);
    let angle = dot(d, v).atan2(dot(d, u));
    angle
        .is_finite()
        .then(|| angle.rem_euclid(std::f64::consts::TAU))
}

fn sweep(c: &Circle) -> Option<f64> {
    let radius = distance(c.start, c.center);
    if distance(c.start, c.end) <= radius * 1e-6 {
        return Some(std::f64::consts::TAU);
    }
    angle_to(c, c.end)
}

/// A circular arc as cubic curves; `project` is affine, so it may be applied to the control points.
fn arc(c: &Circle, project: impl Fn(P3) -> P2) -> Option<Vec<Segment>> {
    let length = dot(c.normal, c.normal).sqrt();
    if !(length > 0.5 && length < 2.0) {
        return None;
    }
    let u = sub(c.start, c.center);
    let v = cross(c.normal.map(|n| n / length), u);
    curves(c.center, u, v, sweep(c)?, project)
}

/// An elliptical arc on the sheet: a circular one, seen in the system of the two radii.
fn ellipse([start, end, center, normal, axis]: [P3; 5], radii: [f64; 2]) -> Option<Vec<Segment>> {
    if !radii.iter().all(|r| *r > 1e-9) {
        return None;
    }
    let u = axis.map(|v| v * radii[0]);
    let v = cross(normal, axis).map(|v| v * radii[1]);
    let angle = |p: P3| {
        let d = sub(p, center);
        (dot(d, v) / radii[1].powi(2)).atan2(dot(d, u) / radii[0].powi(2))
    };
    let from = angle(start);
    let sweep = if distance(start, end) <= radii[0].max(radii[1]) * 1e-6 {
        std::f64::consts::TAU
    } else {
        (angle(end) - from).rem_euclid(std::f64::consts::TAU)
    };
    let (sin, cos) = from.sin_cos();
    let turned = |a: f64, b: f64| [0, 1, 2].map(|i| u[i] * a + v[i] * b);
    curves(center, turned(cos, sin), turned(-sin, cos), sweep, flat)
}

/// `center + u·cos + v·sin` from 0 to `sweep`.
fn curves(
    center: P3,
    u: P3,
    v: P3,
    sweep: f64,
    project: impl Fn(P3) -> P2,
) -> Option<Vec<Segment>> {
    if !sweep.is_finite() {
        return None;
    }
    let pieces = (sweep / std::f64::consts::FRAC_PI_2 - 1e-9).ceil().max(1.0);
    let step = sweep / pieces;
    let k = 4.0 / 3.0 * (step / 4.0).tan();
    let on = |cos: f64, sin: f64| -> P2 {
        project([0, 1, 2].map(|i| center[i] + u[i] * cos + v[i] * sin))
    };
    let mut out = vec![Segment::Move(on(1.0, 0.0))];
    for i in 0..pieces as usize {
        let (a, b) = (step * i as f64, step * (i + 1) as f64);
        let ((sa, ca), (sb, cb)) = (a.sin_cos(), b.sin_cos());
        out.push(Segment::Curve(
            on(ca - k * sa, sa + k * ca),
            on(cb + k * sb, sb - k * cb),
            on(cb, sb),
        ));
    }
    let fine = |p: &P2| p.iter().all(|v| v.is_finite());
    out.iter()
        .all(|s| match s {
            Segment::Move(p) | Segment::Line(p) => fine(p),
            Segment::Curve(a, b, c) => fine(a) && fine(b) && fine(c),
        })
        .then_some(out)
}

/// Pictures put on sheets (logos), with the name of their sheet.
/// Tells the sheet of a picture, which names a sheet or a view: design tables belong to a view.
struct Owners {
    info: String,
    only_sheet: bool,
}

impl Owners {
    fn new(file: &Container, lists: &Lists) -> Self {
        let info = file.stream("docProps/ISolidWorksInformation.xml");
        Owners {
            info: String::from_utf8_lossy(&info.unwrap_or_default()).into_owned(),
            only_sheet: lists.sheets.len() == 1,
        }
    }

    fn on_sheet(&self, owner: &str, sheet: &str) -> bool {
        let escape = |s: &str| {
            s.replace('&', "&amp;")
                .replace('<', "&lt;")
                .replace('>', "&gt;")
        };
        // The list of views: …@file@view@sheet@…
        let place = format!("@{}@{}", escape(owner), escape(sheet));
        let listed = || {
            self.info
                .match_indices(&place)
                .any(|(i, _)| self.info[i + place.len()..].starts_with(['@', '<']))
        };
        self.only_sheet || owner == sheet || listed()
    }
}

fn pictures(file: &Container, skipped: &mut u32) -> Vec<(String, crate::model::Image)> {
    let mut out = Vec::new();
    let Some(data) = file.stream("OleItemInformation/OLE_Item_Data") else {
        return out;
    };
    let mut r = Reader::at(&data, 0);
    let count = r.u32().unwrap_or(0);
    for index in 0..count.min(1000) {
        let Ok((sheet, a, b)) = picture_place(&mut r) else {
            *skipped += count - index;
            break;
        };
        let pixels = file
            .stream(&format!("OleItemInformation/OLE_Item_Image_{index}"))
            .and_then(|png| image::png(&png));
        let Some(mut picture) = pixels else {
            *skipped += 1;
            continue;
        };
        picture.at = [a[0].min(b[0]) * 1000.0, a[1].min(b[1]) * 1000.0];
        picture.width_mm = (a[0] - b[0]).abs() * 1000.0;
        picture.height_mm = (a[1] - b[1]).abs() * 1000.0;
        out.push((sheet, picture));
    }
    out
}

fn picture_place(r: &mut Reader) -> Res<(String, P3, P3)> {
    let sheet = r.string()?;
    r.string()?;
    let corners = (r.point()?, r.point()?);
    r.skip(3)?;
    Ok((sheet, corners.0, corners.1))
}
