//! Drawings built byte by byte: no file of SOLIDWORKS is needed or stored in the repository.

use sw_drawing::model::{Item, Segment};
use sw_drawing::{from_bytes, Error};

#[derive(Default)]
struct Bytes(Vec<u8>);

impl Bytes {
    fn raw(&mut self, b: &[u8]) -> &mut Self {
        self.0.extend_from_slice(b);
        self
    }
    fn zeros(&mut self, n: usize) -> &mut Self {
        self.0.resize(self.0.len() + n, 0);
        self
    }
    fn u16(&mut self, v: u16) -> &mut Self {
        self.raw(&v.to_le_bytes())
    }
    fn u32(&mut self, v: u32) -> &mut Self {
        self.raw(&v.to_le_bytes())
    }
    fn f32(&mut self, v: f32) -> &mut Self {
        self.raw(&v.to_le_bytes())
    }
    fn f64s(&mut self, v: &[f64]) -> &mut Self {
        v.iter().for_each(|v| {
            self.raw(&v.to_le_bytes());
        });
        self
    }
    fn text(&mut self, s: &str) -> &mut Self {
        let units: Vec<u16> = s.encode_utf16().collect();
        self.raw(&[0xff, 0xfe, 0xff, units.len() as u8]);
        units.iter().for_each(|u| {
            self.u16(*u);
        });
        self
    }
    fn class(&mut self, name: &str) -> &mut Self {
        self.u16(0xffff)
            .u16(1)
            .u16(name.len() as u16)
            .raw(name.as_bytes())
    }
    fn style(&mut self, color: u32, layer: i32, pattern: &str) -> &mut Self {
        self.u32(78)
            .u32(12)
            .u32(color)
            .u16(1)
            .f32(-1.0)
            .u32(layer as u32)
            .u32(0)
            .text(pattern)
    }
    fn line(&mut self, a: [f64; 2], b: [f64; 2]) -> &mut Self {
        self.u32(80)
            .u32(4)
            .f64s(&[a[0], a[1], 0.0, b[0], b[1], 0.0])
            .raw(&[0])
    }
    fn label(&mut self, s: &str, at: [f64; 2]) -> &mut Self {
        self.u32(120)
            .u32(10)
            .f64s(&[0.0035])
            .u32(0)
            .zeros(16)
            .u32(8)
            .text("No Such Font")
            .f64s(&[1.0])
            .zeros(8);
        let n = s.encode_utf16().count() as u32;
        self.u32(200)
            .u32(18)
            .f64s(&[at[0], at[1], 0.0])
            .u32(0)
            .f64s(&[0.0])
            .u32(0)
            .text(s)
            .u16(1)
            .u32(n);
        (0..n).for_each(|_| {
            self.f32(0.002);
        });
        self.zeros(12)
    }
    fn table(&mut self, shown: u32) -> &mut Self {
        self.u32(100)
            .u32(23)
            .u32(1)
            .u32(shown)
            .u32(1)
            .text("BOM")
            .zeros(8)
            .text("");
        self.u32(28).u32(25).u32(7)
    }
    fn table_end(&mut self) -> &mut Self {
        self.u32(28).u32(26).u32(7)
    }
}

fn sheet(out: &mut Bytes, name: &str, count: u16, records: &[u8]) {
    out.u16(count)
        .raw(records)
        .f64s(&[0.21, 0.297])
        .text(name)
        .zeros(42);
}

/// Two sheets; the second has a view at scale 1:2 looking along the model's y axis.
fn display_lists() -> Vec<u8> {
    let mut b = Bytes::default();
    b.zeros(20).u32(2);
    b.class("moLineStyle_c")
        .text("CONTINUOUS")
        .text("Solid")
        .u16(1)
        .f64s(&[12.0])
        .raw(&[0]);
    b.u16(0x8001)
        .text("CENTER")
        .text("Center")
        .u16(4)
        .f64s(&[3.0, -0.25, 0.25, -0.25])
        .raw(&[0]);
    b.class("uiLineFontMgr_c")
        .u16(1)
        .text("Visible")
        .class("uiLFConfig_c")
        .text("CONTINUOUS")
        .u32(1)
        .f32(-1.0);
    b.class("uiLayerMgr_c")
        .u32(2)
        .u32(0)
        .text("0")
        .u32(1)
        .text("Off")
        .u32(2)
        .u32(0)
        .u32(3)
        .u32(1)
        .u32(0)
        .u32(0);
    b.u32(2);

    let mut first = Bytes::default();
    first
        .style(0x0000ff, -1, "CENTER")
        .line([0.0, 0.0], [0.1, 0.0])
        .label("Штамп", [0.02, 0.03]);
    first.style(0, 1, "CONTINUOUS").line([0.0, 0.0], [0.0, 0.1]);
    first
        .style(0, 0, "CONTINUOUS")
        .table(0)
        .line([0.5, 0.5], [0.6, 0.6])
        .table_end();
    first.table(1).line([0.05, 0.05], [0.06, 0.05]).table_end();
    sheet(&mut b, "Лист1-Active", 15, &first.0);
    sheet(&mut b, "Лист2", 0, &[]);

    b.u32(2); // views: one in the palette, one on the second sheet
    for placed in [false, true] {
        b.u32(placed.into());
        if placed {
            b.u16(0);
        }
        b.raw(&[1])
            .f64s(&[1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, -1.0, 0.0]);
        b.f64s(&[0.01, 0.0, 0.0])
            .f64s(&[0.5])
            .u16(0)
            .f64s(&[0.1, 0.1])
            .f64s(&[0.0, 1.0])
            .zeros(5);
        b.f64s(&[0.0; 4]).f64s(&[0.06, 0.05, 0.16, 0.15]);
        b.u32(1).u32(2).u32(0).u32(0).u32(0).u32(0).u16(0).zeros(88);
        b.u32(0)
            .u32(0)
            .zeros(40 + 1 + 16 + 72 + 8 + 32 + 20)
            .text("Default")
            .zeros(12);
        if placed {
            b.u16(0);
        }
    }
    b.zeros(40);
    b.0
}

fn curve(b: &mut Bytes, points: &[[f64; 3]], circle: Option<[f64; 12]>) {
    b.u32(5).u32(1).u32(0x301).u32(points.len() as u32);
    points.iter().for_each(|p| {
        b.f64s(p);
    });
    b.raw(&[0]);
    match circle {
        Some(values) => b.u32(1).u32(12).f64s(&values),
        None => b.u32(0),
    };
    b.zeros(20).zeros(32);
}

fn edges() -> Vec<u8> {
    let mut b = Bytes::default();
    b.u32(1)
        .class("uiViewBucket_c")
        .f64s(&[0.0, -1.0, 0.0])
        .u32(2)
        .u32(0)
        .f64s(&[2.0])
        .u32(25);
    b.zeros(12).u32(2); // three empty groups, then the visible edges
    curve(&mut b, &[[-0.1, 0.0, -0.1], [0.1, 0.0, -0.1]], None);
    let ring: Vec<[f64; 3]> = (0..=24)
        .map(|i| (f64::from(i) * std::f64::consts::TAU / 24.0).sin_cos())
        .map(|(s, c)| [0.1 * c, 0.0, 0.1 * s])
        .collect();
    curve(
        &mut b,
        &ring,
        Some([0.0, 0.0, 0.0, 0.1, 0.0, 0.0, 0.1, 0.0, 0.0, 0.0, -1.0, 0.0]),
    );
    b.u32(1); // a hidden edge, not drawn in this view
    curve(&mut b, &[[0.0; 3], [1.0; 3]], None);
    b.zeros(44).u16(1).zeros(100);
    b.0
}

fn container(streams: &[(&str, &[u8])]) -> Vec<u8> {
    let mut b = Bytes::default();
    for (name, data) in streams {
        // A decoy first: right name, broken body.
        let packed = miniz_oxide::deflate::compress_to_vec(data, 6);
        for body in [&vec![0xff; 40], &packed] {
            b.zeros(3).raw(&[0x14, 0, 6, 0, 8, 0]).zeros(8);
            b.u32(body.len() as u32)
                .u32(data.len() as u32)
                .u32(name.len() as u32);
            b.raw(&name.bytes().map(|c| c.rotate_left(4)).collect::<Vec<_>>())
                .raw(body);
        }
    }
    b.0
}

fn drawing() -> Vec<u8> {
    container(&[
        ("Contents/DisplayLists", &display_lists()),
        ("Contents/VBLists", &edges()),
    ])
}

fn ends(item: &Item) -> Option<([f64; 2], [f64; 2])> {
    let Item::Path(p) = item else { return None };
    let Segment::Move(a) = p.segments[0] else {
        return None;
    };
    match *p.segments.last()? {
        Segment::Move(b) | Segment::Line(b) | Segment::Curve(_, _, b) => Some((a, b)),
    }
}

fn close(a: [f64; 2], b: [f64; 2]) -> bool {
    (a[0] - b[0]).hypot(a[1] - b[1]) < 1e-9
}

#[test]
fn sheets_and_what_is_on_them() {
    let d = from_bytes(&drawing(), 0).unwrap();
    assert_eq!(d.skipped, 0);
    let names: Vec<&str> = d.sheets.iter().map(|s| s.name.as_str()).collect();
    assert_eq!(names, ["Лист1", "Лист2"]);
    assert!(
        (d.sheets[0].width_mm - 297.0).abs() < 1e-9 && (d.sheets[0].height_mm - 210.0).abs() < 1e-9
    );

    // A center line, a text, and the line of the shown table; not the hidden layer, not the hidden table.
    let items = &d.sheets[0].items;
    assert_eq!(items.len(), 3, "{items:?}");
    let Item::Path(line) = &items[0] else {
        panic!()
    };
    assert_eq!(line.color, [255, 0, 0]);
    let stroke = line.stroke.as_ref().unwrap();
    assert_eq!(stroke.width_mm, 0.25);
    assert_eq!(stroke.dash_mm, [3.0, 0.25, 0.25, 0.25].map(|v| v * 5.08));
    let Item::Text(text) = &items[1] else {
        panic!()
    };
    assert_eq!((text.text.as_str(), text.bold), ("Штамп", true));
}

#[test]
fn view_edges_are_projected_and_circles_stay_round() {
    let d = from_bytes(&drawing(), 0).unwrap();
    let items = &d.sheets[1].items;
    assert_eq!(items.len(), 2, "{items:?}");
    let (a, b) = ends(&items[0]).unwrap();
    assert!(
        close(a, [60.0, 150.0]) && close(b, [160.0, 150.0]),
        "{a:?} {b:?}"
    );
    let Item::Path(circle) = &items[1] else {
        panic!()
    };
    assert_eq!(circle.segments.len(), 5);
    let (a, b) = ends(&items[1]).unwrap();
    assert!(close(a, [160.0, 100.0]) && close(a, b), "{a:?} {b:?}");
}

#[test]
fn only_the_wanted_sheets() {
    assert_eq!(from_bytes(&drawing(), 1).unwrap().sheets.len(), 1);
    assert_eq!(from_bytes(&drawing(), 9).unwrap().sheets.len(), 2);
}

#[test]
fn pdf_has_a_page_for_each_sheet() {
    let d = from_bytes(&drawing(), 0).unwrap();
    let pdf = sw_drawing::pdf::write(&d, "Чертёж", &mut sw_drawing::fonts::Fonts::new());
    let text = String::from_utf8_lossy(&pdf);
    assert!(text.starts_with("%PDF-1.7") && text.ends_with("%%EOF\n"));
    assert_eq!(text.matches("/Type/Page/").count(), 2);
    assert!(text.contains("/MediaBox[0 0 841.8898 595.2756]"));
    // The cross-reference table points at the objects.
    let start: usize = text
        .rsplit("startxref\n")
        .next()
        .unwrap()
        .lines()
        .next()
        .unwrap()
        .parse()
        .unwrap();
    assert!(pdf[start..].starts_with(b"xref"));
    let table = std::str::from_utf8(&pdf[start..]).unwrap();
    for (i, line) in table
        .lines()
        .skip(3)
        .take_while(|l| l.ends_with(" n "))
        .enumerate()
    {
        let at: usize = line[..10].parse().unwrap();
        assert!(
            pdf[at..].starts_with(format!("{} 0 obj", i + 1).as_bytes()),
            "object {}",
            i + 1
        );
    }
}

#[test]
fn other_files_are_refused() {
    assert!(matches!(from_bytes(b"", 0), Err(Error::NoData(_))));
    assert!(matches!(
        from_bytes(&container(&[("Contents/DisplayLists", b"nothing")]), 0),
        Err(Error::Unknown(_))
    ));
    // Views without their edges would be empty frames.
    let lists = display_lists();
    assert!(matches!(
        from_bytes(&container(&[("Contents/DisplayLists", &lists)]), 0),
        Err(Error::Unknown(_))
    ));
}

#[test]
fn damaged_data_never_panics() {
    let (lists, edges) = (display_lists(), edges());
    let mut fonts = sw_drawing::fonts::Fonts::new();
    let mut read = |a: &[u8], b: &[u8]| {
        if let Ok(d) = from_bytes(
            &container(&[("Contents/DisplayLists", a), ("Contents/VBLists", b)]),
            0,
        ) {
            sw_drawing::pdf::write(&d, "", &mut fonts);
        }
    };
    for cut in (0..lists.len()).step_by(7) {
        read(&lists[..cut], &edges);
    }
    for cut in (0..edges.len()).step_by(7) {
        read(&lists, &edges[..cut]);
    }
    for i in 0..lists.len() {
        let mut bad = lists.clone();
        bad[i] ^= 0xff;
        read(&bad, &edges);
    }
    for i in 0..edges.len() {
        let mut bad = edges.clone();
        bad[i] ^= 0xff;
        read(&lists, &bad);
    }
}
