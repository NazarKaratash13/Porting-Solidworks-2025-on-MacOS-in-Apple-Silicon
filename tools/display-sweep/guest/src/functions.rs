//! The "functions" context: build small models through the API, check the result against numbers
//! worked out by hand, and picture each one for the view check. A wrong number or a failed call is
//! a finding; a crash or a hang is caught like that of any command (Begin, then Command).

use sweep_core::functions as expect;

use super::*;

enum Fail {
    /// The call failed or made nothing.
    Api(String),
    /// The call went through and the result is wrong.
    Wrong(String),
}

impl From<String> for Fail {
    fn from(e: String) -> Fail {
        Fail::Api(e)
    }
}

type Outcome = Result<(), Fail>;

/// One test's documents: closed, unsaved, when it ends.
struct Bench {
    app: Disp,
    dir: String,
    open: Vec<Disp>,
}

impl Bench {
    fn document(&mut self, preference: i32) -> Result<Disp, Fail> {
        let template = self.app.call("GetUserPreferenceStringValue", &[Arg::I(preference)])?.string().unwrap_or_default();
        if template.is_empty() {
            return Err(Fail::Api("в настройках SOLIDWORKS не задан шаблон документа".into()));
        }
        let model = self.app.object("NewDocument", &[Arg::S(&template), Arg::I(0), Arg::F(0.0), Arg::F(0.0)])?;
        self.open.push(model.clone());
        Ok(model)
    }

    fn part(&mut self) -> Result<Disp, Fail> {
        self.document(8)
    }

    /// The 60 × 40 × 10 mm block, with its front face on the Front plane.
    fn block(&mut self) -> Result<Disp, Fail> {
        let model = self.part()?;
        sketch(&model, 0, |s| rectangle(s, [-0.03, -0.02], [0.03, 0.02]))?;
        extrude(&model)?;
        volume_is(&model, expect::BLOCK_VOLUME, "блок 60×40×10")?;
        Ok(model)
    }

    fn close(&mut self) {
        for model in self.open.drain(..).rev() {
            if let Some(title) = model.call("GetTitle", &[]).ok().and_then(|v| v.string()) {
                let _ = self.app.call("QuitDoc", &[Arg::S(&title)]);
                std::thread::sleep(Duration::from_millis(1200));
            }
        }
    }

    fn save(&self, model: &Disp, file: &str) -> Result<String, Fail> {
        let path = format!("{}\\{file}", self.dir.trim_end_matches('\\'));
        let _ = std::fs::remove_file(&path);
        // SaveAs3(name, current version, silent) answers 0 when the file is written.
        let code = model.call("SaveAs3", &[Arg::S(&path), Arg::I(0), Arg::I(1)])?.i64().unwrap_or(-1);
        if code != 0 || !std::path::Path::new(&path).exists() {
            return Err(Fail::Api(format!("SaveAs3 «{file}»: код {code}")));
        }
        Ok(path)
    }
}

/// Draw on the n-th reference plane (0 Front, 1 Top, 2 Right) and leave the sketch.
fn sketch(model: &Disp, plane: usize, draw: impl FnOnce(&Disp) -> com::Result<()>) -> Result<(), Fail> {
    nth_plane(model, plane)?.call("Select2", &[Arg::B(false), Arg::I(0)])?;
    let sketches = model.object("SketchManager", &[])?;
    sketches.call("InsertSketch", &[Arg::B(true)])?;
    // Straight into the database: no snapping to what is already there.
    let _ = sketches.put("AddToDB", Arg::B(true));
    let drawn = draw(&sketches);
    let _ = sketches.put("AddToDB", Arg::B(false));
    sketches.call("InsertSketch", &[Arg::B(true)])?;
    drawn?;
    Ok(())
}

fn rectangle(sketches: &Disp, a: [f64; 2], b: [f64; 2]) -> com::Result<()> {
    sketches.call("CreateCornerRectangle", &[Arg::F(a[0]), Arg::F(a[1]), Arg::F(0.0), Arg::F(b[0]), Arg::F(b[1]), Arg::F(0.0)])?;
    Ok(())
}

fn circle(sketches: &Disp, x: f64, r: f64) -> com::Result<()> {
    sketches.call("CreateCircleByRadius", &[Arg::F(x), Arg::F(0.0), Arg::F(0.0), Arg::F(r)])?;
    Ok(())
}

fn nth_plane(model: &Disp, wanted: usize) -> Result<Disp, Fail> {
    let mut feature = model.object("FirstFeature", &[])?;
    let mut seen = 0;
    for _ in 0..80 {
        if feature.call("GetTypeName2", &[])?.string().as_deref() == Some("RefPlane") {
            if seen == wanted {
                return Ok(feature);
            }
            seen += 1;
        }
        feature = feature.object("GetNextFeature", &[])?;
    }
    Err(Fail::Api("в шаблоне нет трёх плоскостей".into()))
}

fn pick(model: &Disp, kind: &str, at: [f64; 3], append: bool, mark: i32) -> Result<(), Fail> {
    let picked = model
        .object("Extension", &[])?
        .call("SelectByID2", &[Arg::S(""), Arg::S(kind), Arg::F(at[0]), Arg::F(at[1]), Arg::F(at[2]), Arg::B(append), Arg::I(mark), Arg::Nothing, Arg::I(0)])?
        .bool()
        .unwrap_or(false);
    if picked { Ok(()) } else { Err(Fail::Api(format!("не выделяется {kind} в точке {at:?}"))) }
}

fn last_feature(model: &Disp) -> Result<Disp, Fail> {
    Ok(model.object("FeatureByPositionReverse", &[Arg::I(0)])?)
}

fn clear(model: &Disp) {
    let _ = model.call("ClearSelection2", &[Arg::B(true)]);
}

/// Volume in m³, from GetMassProperties (centre ×3, volume, area, mass, …).
fn volume(model: &Disp) -> Result<f64, Fail> {
    model.call("GetMassProperties", &[])?.f64_array().and_then(|a| a.get(3).copied()).ok_or_else(|| Fail::Api("GetMassProperties не вернул объём".into()))
}

fn volume_is(model: &Disp, expected: f64, what: &str) -> Outcome {
    let actual = volume(model)?;
    if expect::near(actual, expected, 1e-4) {
        Ok(())
    } else {
        Err(Fail::Wrong(format!("{what}: объём {:.2} мм³ вместо {:.2}", actual * 1e9, expected * 1e9)))
    }
}

fn faces_are(model: &Disp, expected: i64, what: &str) -> Outcome {
    let bodies = model.call("GetBodies2", &[Arg::I(0), Arg::B(true)])?.disp_array();
    let mut faces = 0;
    for body in &bodies {
        faces += body.call("GetFaceCount", &[])?.i64().unwrap_or(0);
    }
    if bodies.len() == 1 && faces == expected {
        Ok(())
    } else {
        Err(Fail::Wrong(format!("{what}: тел {}, граней {faces} вместо одного тела и {expected}", bodies.len())))
    }
}

fn count_is(actual: i64, expected: i64, what: &str) -> Outcome {
    if actual == expected { Ok(()) } else { Err(Fail::Wrong(format!("{what}: {actual} вместо {expected}"))) }
}

fn chamfer_edge(model: &Disp) -> Outcome {
    clear(model);
    pick(model, "EDGE", [0.03, 0.02, 0.005], false, 1)?;
    // Tangent propagation, angle and distance, 5 mm at 45°.
    model.object("FeatureManager", &[])?.object(
        "InsertFeatureChamfer",
        &[Arg::I(4), Arg::I(1), Arg::F(0.005), Arg::F(std::f64::consts::FRAC_PI_4), Arg::F(0.0), Arg::F(0.0), Arg::F(0.0), Arg::F(0.0)],
    )?;
    clear(model);
    volume_is(model, expect::chamfered_block(0.005), "фаска 5 мм")
}

fn test_block(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    faces_are(&model, 6, "блок")
}

fn test_hole(b: &mut Bench) -> Outcome {
    let model = b.part()?;
    sketch(&model, 0, |s| {
        rectangle(s, [-0.03, -0.02], [0.03, 0.02])?;
        circle(s, 0.0, 0.01)
    })?;
    extrude(&model)?;
    volume_is(&model, expect::holed_block(0.01), "блок с отверстием")?;
    faces_are(&model, 7, "блок с отверстием")
}

fn test_fillet(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    pick(&model, "EDGE", [0.03, 0.02, 0.005], false, 1)?;
    let mut args = vec![Arg::I(195), Arg::F(0.005), Arg::F(0.01), Arg::F(0.0), Arg::I(0), Arg::I(0), Arg::I(0)];
    args.extend((0..7).map(|_| Arg::Empty));
    model.object("FeatureManager", &[])?.object("FeatureFillet3", &args)?;
    clear(&model);
    volume_is(&model, expect::filleted_block(0.005), "скругление R5")?;
    faces_are(&model, 7, "скругление R5")
}

fn test_chamfer(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    chamfer_edge(&model)?;
    faces_are(&model, 7, "фаска 5 мм")
}

fn test_shell(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    pick(&model, "FACE", [0.0, 0.0, 0.01], false, 0)?;
    model.call("InsertFeatureShell", &[Arg::F(0.002), Arg::B(false)])?;
    clear(&model);
    volume_is(&model, expect::shelled_block(0.002), "оболочка 2 мм")?;
    faces_are(&model, 11, "оболочка 2 мм")
}

fn test_mirror(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    sketch(&model, 0, |s| circle(s, 0.02, 0.004))?;
    extrude_by(&model, 0.02)?;
    volume_is(&model, expect::bossed_block(1, 0.004, 0.01), "бобышка")?;
    clear(&model);
    let boss = last_feature(&model)?;
    nth_plane(&model, 2)?.call("Select2", &[Arg::B(false), Arg::I(2)])?;
    boss.call("Select2", &[Arg::B(true), Arg::I(1)])?;
    model.object("FeatureManager", &[])?.object("InsertMirrorFeature", &[Arg::B(false), Arg::B(false), Arg::B(false), Arg::B(false)])?;
    clear(&model);
    volume_is(&model, expect::bossed_block(2, 0.004, 0.01), "зеркальное отражение")
}

fn test_revolve(b: &mut Bench) -> Outcome {
    let model = b.part()?;
    sketch(&model, 0, |s| {
        s.call("CreateCenterLine", &[Arg::F(0.0), Arg::F(-0.01), Arg::F(0.0), Arg::F(0.0), Arg::F(0.01), Arg::F(0.0)])?;
        rectangle(s, [0.01, -0.005], [0.02, 0.005])
    })?;
    last_feature(&model)?.call("Select2", &[Arg::B(false), Arg::I(0)])?;
    let turn = Arg::F(std::f64::consts::TAU);
    model.object("FeatureManager", &[])?.object(
        "FeatureRevolve2",
        &[
            Arg::B(true), Arg::B(true), Arg::B(false), Arg::B(false), Arg::B(false), Arg::B(false), Arg::I(0), Arg::I(0), turn, Arg::F(0.0),
            Arg::B(false), Arg::B(false), Arg::F(0.01), Arg::F(0.01), Arg::I(0), Arg::F(0.0), Arg::F(0.0), Arg::B(true), Arg::B(true), Arg::B(true),
        ],
    )?;
    clear(&model);
    volume_is(&model, expect::ring(0.01, 0.02, 0.01), "повёрнутое кольцо")
}

fn test_suppress_undo(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    chamfer_edge(&model)?;
    let chamfered = expect::chamfered_block(0.005);
    last_feature(&model)?.call("Select2", &[Arg::B(false), Arg::I(0)])?;
    model.call("EditSuppress2", &[])?;
    volume_is(&model, expect::BLOCK_VOLUME, "погашенная фаска")?;
    last_feature(&model)?.call("Select2", &[Arg::B(false), Arg::I(0)])?;
    model.call("EditUnsuppress2", &[])?;
    volume_is(&model, chamfered, "высвеченная фаска")?;
    clear(&model);
    model.call("EditUndo2", &[Arg::I(1)])?;
    volume_is(&model, expect::BLOCK_VOLUME, "после «Отменить»")?;
    model.call("EditRedo2", &[Arg::I(1)])?;
    volume_is(&model, chamfered, "после «Повторить»")
}

fn depth_name(model: &Disp) -> Result<String, Fail> {
    let name = last_feature(model)?.get("Name")?.string().unwrap_or_default();
    Ok(format!("D1@{name}"))
}

fn test_dimension(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    let dimension = model.object("Parameter", &[Arg::S(&depth_name(&model)?)])?;
    dimension.put("SystemValue", Arg::F(0.02))?;
    model.call("ForceRebuild3", &[Arg::B(false)])?;
    volume_is(&model, expect::BLOCK_VOLUME * 2.0, "размер вытяжки 10 → 20 мм")
}

fn test_equation(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    let name = depth_name(&model)?;
    // The unit word ("mm", «мм») and the decimal sign follow the interface language, so the new
    // depth is a ratio of whole numbers in the units of the document.
    let now = model.object("Parameter", &[Arg::S(&name)])?.get("Value")?.f64().unwrap_or(0.0);
    let equation = format!("\"{name}\" = {} / 1000000", (now * 1.5e6).round() as i64);
    let index = model.object("GetEquationMgr", &[])?.call("Add2", &[Arg::I(-1), Arg::S(&equation), Arg::B(true)])?.i64().unwrap_or(-1);
    if index < 0 {
        return Err(Fail::Api(format!("уравнение {equation} не добавлено")));
    }
    model.call("ForceRebuild3", &[Arg::B(false)])?;
    volume_is(&model, expect::BLOCK_VOLUME * 1.5, "уравнение: вытяжка 15 мм")
}

fn test_configuration(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    model.object("AddConfiguration3", &[Arg::S("sweep"), Arg::S(""), Arg::S(""), Arg::I(0)])?;
    count_is(model.call("GetConfigurationCount", &[])?.i64().unwrap_or(0), 2, "число конфигураций")?;
    volume_is(&model, expect::BLOCK_VOLUME, "новая конфигурация")
}

fn test_properties(b: &mut Bench) -> Outcome {
    let model = b.part()?;
    let manager = model.object("Extension", &[])?.object("CustomPropertyManager", &[Arg::S("")])?;
    let value = "Деталь №7 «проверка» Ø5";
    manager.call("Add3", &[Arg::S("sweep"), Arg::I(30), Arg::S(value), Arg::I(1)])?;
    let read = manager.call("Get", &[Arg::S("sweep")])?.string().unwrap_or_default();
    if read == value { Ok(()) } else { Err(Fail::Wrong(format!("свойство прочитано как «{read}» вместо «{value}»"))) }
}

fn test_export(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    let mut wrong = Vec::new();
    for extension in ["stl", "step", "igs", "x_t"] {
        let path = b.save(&model, &format!("sweep-export.{extension}"))?;
        let bytes = std::fs::read(&path).map_err(|e| Fail::Api(e.to_string()))?;
        let checked = if extension == "stl" { expect::check_stl(&bytes, expect::BLOCK_VOLUME) } else { expect::check_export(extension, &bytes) };
        if let Err(e) = checked {
            wrong.push(format!("{extension}: {e}"));
        }
        let _ = std::fs::remove_file(&path);
    }
    if wrong.is_empty() { Ok(()) } else { Err(Fail::Wrong(wrong.join("; "))) }
}

fn test_reopen(b: &mut Bench) -> Outcome {
    let model = b.block()?;
    chamfer_edge(&model)?;
    let path = b.save(&model, "sweep-reopen.sldprt")?;
    b.close();
    let again = b.app.object("OpenDoc", &[Arg::S(&path), Arg::I(1)])?;
    b.open.push(again.clone());
    volume_is(&again, expect::chamfered_block(0.005), "после сохранения и повторного открытия")?;
    faces_are(&again, 7, "после повторного открытия")
}

fn test_assembly(b: &mut Bench) -> Outcome {
    let part = b.block()?;
    let path = b.save(&part, "sweep-component.sldprt")?;
    let assembly = b.document(9)?;
    let place = |x: f64| {
        assembly.object("AddComponent5", &[Arg::S(&path), Arg::I(0), Arg::S(""), Arg::B(false), Arg::S(""), Arg::F(x), Arg::F(0.0), Arg::F(0.0)])
    };
    place(0.0)?;
    place(0.1)?;
    assembly.call("ForceRebuild3", &[Arg::B(false)])?;
    count_is(assembly.call("GetComponentCount", &[Arg::B(true)])?.i64().unwrap_or(0), 2, "компонентов в сборке")?;
    volume_is(&assembly, expect::BLOCK_VOLUME * 2.0, "объём сборки из двух деталей")?;
    let detection = assembly.object("InterferenceDetectionManager", &[])?;
    let apart = detection.call("GetInterferenceCount", &[])?.i64().unwrap_or(-1);
    let _ = detection.call("Done", &[]);
    count_is(apart, 0, "пересечений у раздвинутых деталей")?;
    place(0.03)?;
    let detection = assembly.object("InterferenceDetectionManager", &[])?;
    let over = detection.call("GetInterferenceCount", &[])?.i64().unwrap_or(-1);
    let _ = detection.call("Done", &[]);
    if over >= 1 { Ok(()) } else { Err(Fail::Wrong(format!("пересечение деталей не найдено ({over})"))) }
}

fn test_drawing(b: &mut Bench) -> Outcome {
    let part = b.block()?;
    let path = b.save(&part, "sweep-drawn.sldprt")?;
    // The view names follow the interface language; "*Normal To" comes first, then "*Front".
    let front = part.call("GetModelViewNames", &[])?.string_array().into_iter().nth(1).ok_or_else(|| Fail::Api("GetModelViewNames не вернул виды".into()))?;
    let drawing = b.document(10)?;
    drawing.object("CreateDrawViewFromModelView3", &[Arg::S(&path), Arg::S(&front), Arg::F(0.08), Arg::F(0.08), Arg::F(0.0)])?;
    if drawing.call("Create3rdAngleViews2", &[Arg::S(&path)])?.bool() != Some(true) {
        return Err(Fail::Api("Create3rdAngleViews2 не создал три вида".into()));
    }
    // The first "view" is the sheet itself.
    let mut view = drawing.object("GetFirstView", &[])?;
    let mut views = 0;
    while let Ok(next) = view.object("GetNextView", &[]) {
        view = next;
        views += 1;
        if views > 16 {
            break;
        }
    }
    count_is(views, 4, "видов на чертеже")
}

type Test = fn(&mut Bench) -> Outcome;

const TESTS: &[(&str, Test)] = &[
    ("block", test_block),
    ("hole", test_hole),
    ("fillet", test_fillet),
    ("chamfer", test_chamfer),
    ("shell", test_shell),
    ("mirror", test_mirror),
    ("revolve", test_revolve),
    ("suppress_undo", test_suppress_undo),
    ("dimension", test_dimension),
    ("equation", test_equation),
    ("configuration", test_configuration),
    ("properties", test_properties),
    ("export", test_export),
    ("reopen", test_reopen),
    ("assembly", test_assembly),
    ("drawing", test_drawing),
];

/// The tests this run asks for: all, or those --only names.
pub fn wanted(options: &Options) -> Vec<String> {
    TESTS
        .iter()
        .map(|(name, _)| *name)
        .filter(|name| {
            options.only.is_empty()
                || options.only.iter().any(|o| match o.strip_prefix('=') {
                    Some(exact) => exact.eq_ignore_ascii_case(name),
                    None => name.contains(&o.to_ascii_lowercase()),
                })
        })
        .map(String::from)
        .collect()
}

impl Sweep {
    pub(super) fn functions(&mut self, frame: Option<u64>) -> Next {
        let names = wanted(&self.options);
        for (number, (name, test)) in TESTS.iter().enumerate() {
            if !names.iter().any(|n| n == name) || self.options.skip.contains(&("functions".to_string(), name.to_string())) {
                continue;
            }
            if STOP.load(std::sync::atomic::Ordering::SeqCst) {
                return Next::Stop;
            }
            let started = Instant::now();
            let subject = format!("functions / {name}");
            emit(&Event::Begin { context: "functions".into(), name: name.to_string(), id: number as i32 });
            let mut bench = Bench { app: self.app.clone(), dir: self.options.out_dir.clone(), open: Vec::new() };
            let mut outcome = test(&mut bench);
            // The model the test ended on: rebuild errors, then how it looks on the screen.
            if let Some(model) = bench.open.last().cloned() {
                let errors = model.object("Extension", &[]).ok().and_then(|e| e.call("GetWhatsWrongCount", &[]).ok()).and_then(|v| v.i64()).unwrap_or(0);
                if errors > 0 && outcome.is_ok() {
                    outcome = Err(Fail::Wrong(format!("ошибок перестроения в дереве: {errors}")));
                }
                if self.options.reference.is_none() {
                    let _ = model.call("ViewZoomtofit2", &[]);
                    self.shot(&model, &format!("func-{name}"));
                }
            } else if let Some(frame) = frame {
                let rect = win::rect_of(win::hwnd(frame));
                self.host.capture(frame, rect, name);
            }
            let lost = self.process.as_ref().is_some_and(|p| p.exited());
            let again = format!("повторить: display-sweep night --no-restart -- --contexts functions --only ={name}");
            match &outcome {
                Err(Fail::Api(e)) if !lost => problem("FUNCTION_FAILED", "medium", subject.clone(), format!("{e}; {again}")),
                Err(Fail::Wrong(e)) if !lost => problem("FUNCTION_WRONG", "high", subject.clone(), format!("{e}; {again}")),
                _ => {}
            }
            let status = if lost { "LOST" } else if outcome.is_ok() { "PASS" } else { "FAIL" };
            *self.totals.entry(status).or_default() += 1;
            emit(&Event::Command(CommandRecord {
                context: "functions".into(),
                name: name.to_string(),
                id: number as i32,
                status: status.into(),
                seconds: started.elapsed().as_secs_f64(),
                windows: vec![],
                stuck: false,
                lost: vec![],
                tried: vec![],
                late_ms: None,
            }));
            if !lost {
                bench.close();
            }
            if lost || self.process.as_ref().is_some_and(|p| p.exited()) {
                self.fatal = true;
                problem("CRASH", "critical", subject, "SOLIDWORKS завершился во время проверки или при закрытии её документов");
                return Next::Stop;
            }
        }
        Next::Go
    }
}
