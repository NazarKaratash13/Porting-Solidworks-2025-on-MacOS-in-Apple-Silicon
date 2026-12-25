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
    lists_with(15, &first.0, 0, false)
}

/// `older` leaves out the second list of a view, as SOLIDWORKS 2019 does.
fn lists_with(count: u16, records: &[u8], pieces: u32, older: bool) -> Vec<u8> {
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

    sheet(&mut b, "Лист1-Active", count, records);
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
        b.u32(0).u32(0).u32(pieces);
        for _ in 0..pieces {
            b.u32(1).f64s(&[0.0; 3]);
        }
        b.u32(pieces).zeros(24 * pieces as usize);
        b.zeros(32 + 1 + 16 + 72 + 8 + 32 + 20)
            .text("Default")
            .zeros(12);
        if placed && !older {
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

/// A drawing whose first sheet has these records, without edges in its view.
fn items(count: u16, records: &Bytes) -> Vec<Item> {
    let mut empty = Bytes::default();
    empty.u32(1);
    bucket(&mut empty, true, [0.0, -1.0, 0.0], |_| 0);
    let file = container(&[
        (
            "Contents/DisplayLists",
            &lists_with(count, &records.0, 0, false),
        ),
        ("Contents/VBLists", &empty.0),
    ]);
    let mut d = from_bytes(&file, 0).unwrap();
    assert_eq!(d.skipped, 0);
    d.sheets.swap_remove(0).items
}

/// A bucket with visible edges only; `edges` writes them and returns their number.
fn bucket(b: &mut Bytes, first: bool, z: [f64; 3], edges: impl Fn(&mut Bytes) -> u32) {
    if first {
        b.class("uiViewBucket_c");
    } else {
        b.u16(0x8001);
    }
    b.f64s(&z).u32(2).u32(0).f64s(&[2.0]).u32(25).zeros(12);
    let mut curves = Bytes::default();
    let count = edges(&mut curves);
    b.u32(count).raw(&curves.0).zeros(48).u16(1);
}

#[test]
fn polylines_and_elliptical_arcs() {
    let mut r = Bytes::default();
    r.u32(48 + 72).u32(5).u32(3);
    r.f64s(&[0.01, 0.0, 0.0, 0.02, 0.0, 0.0, 0.02, 0.03, 0.0])
        .u32(0);
    r.u32(168)
        .u32(3)
        .f64s(&[0.05, 0.02, 0.0])
        .f64s(&[0.03, 0.03, 0.0]); // a quarter, from the first axis on
    r.f64s(&[0.03, 0.02, 0.0])
        .f64s(&[0.0, 0.0, 1.0])
        .f64s(&[1.0, 0.0, 0.0]);
    r.f64s(&[0.02, 0.01]);
    let items = items(2, &r);
    let (a, b) = ends(&items[0]).unwrap();
    assert!(
        close(a, [10.0, 0.0]) && close(b, [20.0, 30.0]),
        "{a:?} {b:?}"
    );
    let (a, b) = ends(&items[1]).unwrap();
    assert!(
        close(a, [50.0, 20.0]) && close(b, [30.0, 30.0]),
        "{a:?} {b:?}"
    );
}

#[test]
fn the_first_of_two_equal_lines_is_seen() {
    let mut r = Bytes::default();
    r.style(0, -1, "CONTINUOUS").line([0.0, 0.0], [0.1, 0.0]);
    r.style(0xc0c0c0, -1, "CONTINUOUS")
        .line([0.1, 0.0], [0.0, 0.0]);
    let items = items(4, &r);
    assert_eq!(items.len(), 1, "{items:?}");
    assert!(matches!(&items[0], Item::Path(p) if p.color == [0, 0, 0]));
}

#[test]
fn origins_are_not_printed_but_what_follows_is() {
    let mut r = Bytes::default();
    r.u32(63)
        .u32(9)
        .u32(0xf)
        .zeros(30)
        .line([0.0, 0.0], [0.1, 0.0]);
    r.style(0, -1, "CONTINUOUS").line([0.0, 0.0], [0.0, 0.1]);
    let items = items(4, &r);
    assert_eq!(items.len(), 1, "{items:?}");
    assert!(close(ends(&items[0]).unwrap().1, [0.0, 100.0]));
}

#[test]
fn older_symbols_become_characters() {
    let mut r = Bytes::default();
    r.u32(146)
        .u32(19)
        .f64s(&[0.01, 0.02, 0.0])
        .u32(0)
        .f64s(&[0.0, 0.005]);
    r.text("MOD").text("DIAM");
    r.line([0.0, 0.0], [0.1, 0.0]);
    let items = items(2, &r);
    assert!(matches!(&items[0], Item::Text(t) if t.text == "Ø" && close(t.at, [10.0, 20.0])));
    assert_eq!(items.len(), 2);
}

#[test]
fn a_broken_view_is_drawn_from_its_pieces() {
    let mut b = Bytes::default();
    b.u32(1);
    bucket(&mut b, true, [0.0, 0.0, 1.0], |_| 0);
    // Between the buckets: something that only starts like one.
    b.zeros(7)
        .u16(0x8001)
        .f64s(&[0.0, 0.0, 1.0])
        .u32(2)
        .u32(0)
        .f64s(&[2.0])
        .raw(&[0xff; 20]);
    for x in [-0.02, 0.02] {
        bucket(&mut b, false, [0.0, 0.0, 1.0], |c| {
            curve(c, &[[x, 0.0, 0.0], [x, 0.01, 0.0]], None);
            1
        });
        b.zeros(9);
    }
    let file = container(&[
        ("Contents/DisplayLists", &lists_with(0, &[], 2, false)),
        ("Contents/VBLists", &b.0),
    ]);
    let d = from_bytes(&file, 0).unwrap();
    let items = &d.sheets[1].items;
    assert_eq!(items.len(), 2, "{items:?}");
    assert!(close(ends(&items[0]).unwrap().0, [80.0, 100.0]));
    assert!(close(ends(&items[1]).unwrap().0, [120.0, 100.0]));
}

#[test]
fn an_edge_keeps_its_own_line_format() {
    let mut b = Bytes::default();
    b.u32(1);
    bucket(&mut b, true, [0.0, -1.0, 0.0], |c| {
        c.u32(5)
            .u32(1)
            .u32(0x301)
            .u32(2)
            .f64s(&[0.0, 0.0, 0.0, 0.1, 0.0, 0.0]);
        c.raw(&[1])
            .text("CENTER")
            .u16(3)
            .f32(-1.0)
            .u32(0x0000ff)
            .u32(0);
        c.u32(0).zeros(20 + 32);
        1
    });
    let file = container(&[
        ("Contents/DisplayLists", &lists_with(0, &[], 0, false)),
        ("Contents/VBLists", &b.0),
    ]);
    let d = from_bytes(&file, 0).unwrap();
    let Item::Path(p) = &d.sheets[1].items[0] else {
        panic!()
    };
    let stroke = p.stroke.as_ref().unwrap();
    assert_eq!(
        (p.color, stroke.width_mm, stroke.dash_mm.len()),
        ([255, 0, 0], 0.5, 4)
    );
}

#[test]
fn files_of_2019_have_single_precision_edges() {
    let mut b = Bytes::default();
    b.u32(1);
    bucket(&mut b, true, [0.0, -1.0, 0.0], |c| {
        for _ in 0..2 {
            c.u32(5).u32(1).u32(0).u32(2);
            [-0.1f32, 0.0, -0.1, 0.1, 0.0, -0.1].iter().for_each(|v| {
                c.f32(*v);
            });
            c.raw(&[0]).u32(0).zeros(20 + 24);
        }
        2
    });
    let file = container(&[
        ("Contents/DisplayLists", &lists_with(0, &[], 0, true)),
        ("Contents/VBLists", &b.0),
    ]);
    let d = from_bytes(&file, 0).unwrap();
    assert_eq!(d.sheets[1].items.len(), 2);
    let (a, _) = ends(&d.sheets[1].items[0]).unwrap();
    assert!(
        (a[0] - 60.0).abs() < 1e-4 && (a[1] - 150.0).abs() < 1e-4,
        "{a:?}"
    );
}

#[test]
fn the_picture_of_a_view_is_on_its_sheet_or_counted() {
    let mut png = Bytes::default();
    let chunk = |b: &mut Bytes, kind: &[u8; 4], data: &[u8]| {
        b.raw(&(data.len() as u32).to_be_bytes())
            .raw(kind)
            .raw(data)
            .u32(0);
    };
    png.raw(b"\x89PNG\r\n\x1a\n");
    chunk(&mut png, b"IHDR", &[0, 0, 0, 1, 0, 0, 0, 1, 8, 2, 0, 0, 0]);
    let pixel = miniz_oxide::deflate::compress_to_vec_zlib(&[0, 9, 8, 7], 6);
    chunk(&mut png, b"IDAT", &pixel);
    chunk(&mut png, b"IEND", &[]);
    let mut place = Bytes::default();
    place.u32(1).text("View & 1").text("AbsoluteView");
    place
        .f64s(&[0.01, 0.04, 0.0, 0.03, 0.02, 0.0])
        .raw(&[1, 0, 1]);
    for (info, on_sheet) in [
        ("7:@@Default@0@a.sldprt@View &amp; 1@Лист2</a>", 1),
        ("", 0),
    ] {
        let file = container(&[
            ("Contents/DisplayLists", &display_lists()),
            ("Contents/VBLists", &edges()),
            ("OleItemInformation/OLE_Item_Data", &place.0),
            ("OleItemInformation/OLE_Item_Image_0", &png.0),
            ("docProps/ISolidWorksInformation.xml", info.as_bytes()),
        ]);
        let d = from_bytes(&file, 0).unwrap();
        let images = |i: usize| {
            let items = &d.sheets[i].items;
            items.iter().filter(|i| matches!(i, Item::Image(_))).count()
        };
        assert_eq!(
            (images(0), images(1), d.skipped),
            (0, on_sheet, 1 - on_sheet as u32)
        );
    }
}

#[test]
fn letters_of_a_replaced_font_keep_their_own_steps() {
    let d = from_bytes(&drawing(), 1).unwrap();
    let pdf = sw_drawing::pdf::write(&d, "", &mut sw_drawing::fonts::Fonts::new());
    let start = pdf.windows(7).position(|w| w == b"stream\n").unwrap() + 7;
    let page = match miniz_oxide::inflate::decompress_to_vec_zlib(&pdf[start..]) {
        Ok(page) => String::from_utf8(page).unwrap(),
        Err(e) => panic!("{e:?}"),
    };
    let Some(text) = page.lines().find(|l| l.ends_with("TJ")) else {
        eprintln!("SKIP: no fonts on this computer");
        return;
    };
    // Five letters and no shifts between them, though the file has a step for each letter of its own font.
    assert_eq!(text.matches('<').count(), 5, "{text}");
    assert!(!text.trim_end_matches(" TJ").contains(' '), "{text}");
}
