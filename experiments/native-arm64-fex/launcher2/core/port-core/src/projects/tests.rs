use super::document::tests::{sample, text};
use super::*;
use std::fs;
use std::os::unix::fs::symlink;

/// Held by tests that leave "~$" files or run a program that owns them.
static PROGRAMS: std::sync::Mutex<()> = std::sync::Mutex::new(());

struct Place {
    dir: PathBuf,
    roots: Roots,
}

impl Drop for Place {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.dir);
    }
}

impl Place {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("port-projects-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("work")).unwrap();
        fs::create_dir_all(dir.join("data")).unwrap();
        let dir = dir.canonicalize().unwrap();
        let roots = Roots {
            data: dir.join("data"),
            legacy: None,
            logs: dir.join("logs"),
            preview: false,
            home: None,
        };
        Self { dir, roots }
    }

    fn project(&self) -> PathBuf {
        self.dir.join("work/Редуктор")
    }

    fn put(&self, path: &str, bytes: &[u8]) {
        let p = self.project().join(path);
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(p, bytes).unwrap();
    }

    fn get(&self, path: &str) -> Option<Vec<u8>> {
        fs::read(self.project().join(path)).ok()
    }

    /// Files as if nobody had touched them for a minute.
    fn rest(&self) {
        let then = std::time::SystemTime::now() - std::time::Duration::from_secs(60);
        for f in scan::scan(&self.project()).unwrap().files.values() {
            fs::File::open(&f.path).unwrap().set_modified(then).unwrap();
        }
    }

    fn create(&self) -> String {
        fs::create_dir_all(self.project()).unwrap();
        let req = CreateRequest {
            path: self.project().to_string_lossy().into(),
            comment: "Начало".into(),
            author: "Назарий".into(),
            ..Default::default()
        };
        create(&self.roots, &req).unwrap().entry.id
    }

    fn save(&self, id: &str, comment: &str) -> Version {
        save(&self.roots, id, comment, "Назарий").unwrap()
    }

    fn restore(&self, id: &str, version: &str, paths: Option<Vec<String>>) -> CoreResult<Version> {
        let req = restore::Request {
            version: version.into(),
            paths,
            comment: String::new(),
            author: "Назарий".into(),
        };
        restore::run(&self.roots, id, &req)
    }

    fn all(&self, id: &str) -> Vec<Version> {
        versions(&self.roots, id, None).unwrap()
    }

    /// The branch of the history as another git client would see it, `fsck` included.
    fn fsck(&self, id: &str) {
        let git = self
            .roots
            .data
            .join("projects")
            .join(id)
            .join("history.git");
        let out = std::process::Command::new("git")
            .args(["-c", "safe.directory=*", "fsck", "--full", "--strict"])
            .env("GIT_DIR", git)
            .output();
        if let Ok(out) = out {
            assert!(
                out.status.success(),
                "{}",
                String::from_utf8_lossy(&out.stderr)
            );
        }
    }
}

fn code<T: std::fmt::Debug>(r: CoreResult<T>) -> String {
    r.unwrap_err().code
}

fn part(seed: u32) -> Vec<u8> {
    sample(&[
        ("Contents/Config-0", text(seed, 20_000)),
        ("Contents/DisplayLists", text(9, 60_000)),
    ])
}

#[test]
fn saves_and_restores_everything() {
    let _alone = PROGRAMS.lock().unwrap();
    let p = Place::new("restore");
    p.put("Вал.SLDPRT", &part(1));
    p.put("Крепёж/Болт.SLDPRT", &part(2));
    p.put("заметки.txt", b"one");
    p.put("~$Вал.SLDPRT", b"ehm\0");
    p.put(".DS_Store", b"x");
    let id = p.create();

    let v1 = &p.all(&id)[0];
    assert_eq!(
        (v1.number, v1.added, v1.comment.as_str()),
        (Some(1), 3, "Начало")
    );
    assert_eq!(v1.names[2], "заметки.txt");
    assert_eq!(status(&p.roots, &id).unwrap().changed, 0);
    assert_eq!(code(save(&p.roots, &id, "", "")), "nothing_changed");

    p.put("Вал.SLDPRT", &part(3));
    p.put("Новая/Втулка.SLDPRT", &part(4));
    fs::remove_file(p.project().join("заметки.txt")).unwrap();
    fs::rename(
        p.project().join("Крепёж/Болт.SLDPRT"),
        p.project().join("Крепёж/Винт.SLDPRT"),
    )
    .unwrap();
    let s = status(&p.roots, &id).unwrap();
    let states: Vec<_> = s.files.iter().map(|f| (f.path.as_str(), f.state)).collect();
    assert_eq!(
        states,
        [
            ("Вал.SLDPRT", State::Modified),
            ("Крепёж/Винт.SLDPRT", State::Renamed),
            ("Новая/Втулка.SLDPRT", State::Added),
            ("заметки.txt", State::Deleted),
        ]
    );
    assert_eq!(s.files[1].old_path.as_deref(), Some("Крепёж/Болт.SLDPRT"));

    // Restoring keeps the unsaved work as a version of its own.
    let back = p.restore(&id, &v1.id, None).unwrap();
    assert_eq!(
        (back.number, back.kind, back.from_number),
        (Some(3), Kind::Restored, Some(1))
    );
    assert_eq!(p.get("Вал.SLDPRT").unwrap(), part(1));
    assert_eq!(p.get("Крепёж/Болт.SLDPRT").unwrap(), part(2));
    assert_eq!(p.get("заметки.txt").unwrap(), b"one");
    assert!(
        !p.project().join("Новая").exists(),
        "the folder it leaves empty goes"
    );
    assert_eq!(
        p.get("~$Вал.SLDPRT").unwrap(),
        b"ehm\0",
        "files history ignores stay"
    );
    assert_eq!(status(&p.roots, &id).unwrap().changed, 0);
    let all = p.all(&id);
    assert_eq!(all.len(), 3);
    assert_eq!(all[1].kind, Kind::BeforeRestore);

    // Undoing the restore is a restore of that version.
    p.restore(&id, &all[1].id, None).unwrap();
    assert_eq!(p.get("Вал.SLDPRT").unwrap(), part(3));
    assert_eq!(p.get("Новая/Втулка.SLDPRT").unwrap(), part(4));
    assert!(p.get("заметки.txt").is_none());
    assert_eq!(p.all(&id).len(), 4, "nothing unsaved: no extra version");
    assert_eq!(code(p.restore(&id, &all[1].id, None)), "nothing_changed");
    p.fsck(&id);
}

#[test]
fn restores_one_file_and_shows_old_ones() {
    let p = Place::new("one");
    p.put("A.SLDPRT", &part(1));
    p.put("B.SLDPRT", &part(2));
    let id = p.create();
    let v1 = p.all(&id)[0].id.clone();
    p.put("A.SLDPRT", &part(3));
    p.save(&id, "second");
    p.put("B.SLDPRT", &part(4));
    let v3 = p.save(&id, "third");
    p.restore(&id, &v1, Some(vec!["A.SLDPRT".into()])).unwrap();
    assert_eq!(
        (p.get("A.SLDPRT").unwrap(), p.get("B.SLDPRT").unwrap()),
        (part(1), part(4))
    );
    assert_eq!(
        code(p.restore(&id, &v1, Some(vec!["C.SLDPRT".into()]))),
        "not_found"
    );
    assert_eq!(code(p.restore(&id, "0123", None)), "version_missing");

    let numbers: Vec<_> = versions(&p.roots, &id, Some("A.SLDPRT"))
        .unwrap()
        .iter()
        .map(|v| v.number)
        .collect();
    assert_eq!(numbers, [Some(4), Some(2), Some(1)]);

    let old = file(&p.roots, &id, &v1, "B.SLDPRT").unwrap();
    assert!(old.ends_with("/B.SLDPRT"));
    assert_eq!(fs::read(&old).unwrap(), part(2));

    let rows = version_files(&p.roots, &id, &v3.id, None).unwrap();
    assert_eq!(
        (rows[0].state, rows[1].state),
        (State::Same, State::Modified)
    );
    assert_eq!(rows[1].size, part(4).len() as u64);
    let rows = version_files(&p.roots, &id, &v1, Some("now")).unwrap();
    assert_eq!(
        (rows[0].state, rows[1].state),
        (State::Same, State::Modified)
    );

    let copy = p.dir.join("work/copy");
    export(&p.roots, &id, &v1, copy.to_str().unwrap()).unwrap();
    assert_eq!(fs::read(copy.join("A.SLDPRT")).unwrap(), part(1));
    assert_eq!(
        code(export(&p.roots, &id, &v1, copy.to_str().unwrap())),
        "folder_exists"
    );
    let inside = p.project().join("copy");
    assert_eq!(
        code(export(&p.roots, &id, &v1, inside.to_str().unwrap())),
        "copy_inside_project"
    );
}

#[test]
fn a_failed_restore_puts_everything_back() {
    let p = Place::new("undo");
    p.put("A.SLDPRT", &part(1));
    p.put("sub/B.SLDPRT", &part(2));
    let id = p.create();
    let v1 = p.all(&id)[0].id.clone();
    p.put("A.SLDPRT", &part(3));
    fs::remove_dir_all(p.project().join("sub")).unwrap();
    // A link where a folder has to be: writing through it would leave the project.
    fs::create_dir(p.dir.join("elsewhere")).unwrap();
    symlink(p.dir.join("elsewhere"), p.project().join("sub")).unwrap();
    assert_eq!(code(p.restore(&id, &v1, None)), "file_busy");
    assert_eq!(p.get("A.SLDPRT").unwrap(), part(3));
    assert_eq!(fs::read_dir(p.dir.join("elsewhere")).unwrap().count(), 0);
    let s = status(&p.roots, &id).unwrap();
    assert_eq!(
        (s.changed, s.interrupted.is_none(), s.skipped.len()),
        (0, true, 1)
    );
    assert!(!p.project().join(".launcher-restore").exists());
}

#[test]
fn continues_after_a_crash() {
    let p = Place::new("crash");
    p.put("A.SLDPRT", &part(1));
    p.put("B.SLDPRT", &part(2));
    let id = p.create();
    let v1 = p.all(&id)[0].id.clone();
    p.put("A.SLDPRT", &part(3));
    p.put("B.SLDPRT", &part(4));
    let v2 = p.save(&id, "").id;
    // The state in which a power failure leaves a restore of version 1: A replaced, B moved out only.
    let staging = p.project().join(".launcher-restore");
    fs::create_dir(&staging).unwrap();
    fs::write(
        staging.join("plan.json"),
        br#"{"old":["A.SLDPRT","B.SLDPRT"]}"#,
    )
    .unwrap();
    fs::rename(p.project().join("A.SLDPRT"), staging.join("old-0")).unwrap();
    fs::rename(p.project().join("B.SLDPRT"), staging.join("old-1")).unwrap();
    p.put("A.SLDPRT", &part(1));
    let home = p.roots.data.join("projects").join(&id);
    let mark = restore::Interrupted {
        version: v1.clone(),
        paths: None,
        before: v2.clone(),
    };
    crate::fsx::write_atomic_json(&home.join("interrupted.json"), &mark).unwrap();

    let s = status(&p.roots, &id).unwrap();
    assert_eq!(s.interrupted.unwrap().before, v2);
    assert_eq!(
        p.get("B.SLDPRT").unwrap(),
        part(4),
        "the file that was missing is back"
    );
    assert!(!staging.exists());
    assert!(
        autosave(&p.roots, &id, "").unwrap().is_none(),
        "no automatic version of a mixture"
    );
    p.restore(&id, &v1, None).unwrap();
    assert_eq!(
        (p.get("A.SLDPRT").unwrap(), p.get("B.SLDPRT").unwrap()),
        (part(1), part(2))
    );
    assert!(status(&p.roots, &id).unwrap().interrupted.is_none());

    // A plan that names files outside the project is not followed.
    fs::create_dir(&staging).unwrap();
    fs::write(staging.join("plan.json"), br#"{"old":["../stolen"]}"#).unwrap();
    fs::write(staging.join("old-0"), b"x").unwrap();
    status(&p.roots, &id).unwrap();
    assert!(!p.dir.join("work/stolen").exists());
}

#[test]
fn automatic_versions_and_notes() {
    let p = Place::new("auto");
    p.put("A.SLDPRT", &part(1));
    let id = p.create();
    assert_eq!(
        code(autosave(&p.roots, &id, "")),
        "file_busy",
        "a file written this second"
    );
    p.rest();
    assert!(autosave(&p.roots, &id, "").unwrap().is_none());
    p.put("A.SLDPRT", &part(2));
    p.rest();
    let a = autosave(&p.roots, &id, "").unwrap().unwrap();
    assert_eq!((a.number, a.kind, a.modified), (None, Kind::Auto, 1));
    assert!(
        autosave(&p.roots, &id, "").unwrap().is_none(),
        "the same state is not saved twice"
    );
    let v2 = p.save(&id, "manual");
    assert_eq!((v2.number, v2.modified), (Some(2), 1));
    let kinds: Vec<_> = p.all(&id).iter().map(|v| v.kind).collect();
    assert_eq!(kinds, [Kind::Saved, Kind::Auto, Kind::Saved]);

    let change = |c: Annotation, v: &str| annotate(&p.roots, &id, v, &c).unwrap();
    let noted = change(
        Annotation {
            add_note: Some(" После печати: мало ".into()),
            release: Some("В цех".into()),
            ..Default::default()
        },
        &v2.id,
    );
    assert_eq!(
        (noted.notes[0].text.as_str(), noted.release.as_deref()),
        ("После печати: мало", Some("В цех"))
    );
    let edited = change(
        Annotation {
            comment: Some("новый".into()),
            remove_note: Some(noted.notes[0].id.clone()),
            remove_release: true,
            ..Default::default()
        },
        &v2.id,
    );
    assert_eq!(
        (edited.comment.as_str(), edited.notes.len(), edited.release),
        ("новый", 0, None)
    );

    // Thinning: a named automatic version stays, a plain one goes when it is too old.
    let session = Session::open(&p.roots, &id).unwrap();
    let year = now() + 400 * 86_400;
    thin(&session.store, year, None).unwrap();
    assert_eq!(session.store.autos().unwrap().len(), 1);
    drop(session);
    change(
        Annotation {
            comment: Some("важная".into()),
            ..Default::default()
        },
        &a.id,
    );
    let session = Session::open(&p.roots, &id).unwrap();
    thin(&session.store, year, Some(30)).unwrap();
    assert_eq!(session.store.autos().unwrap().len(), 1);
    drop(session);
    change(
        Annotation {
            comment: Some(String::new()),
            ..Default::default()
        },
        &a.id,
    );
    p.restore(&id, &a.id, None).unwrap_err(); // the same content as version 2
}

#[test]
fn folders_that_cannot_be_projects() {
    let mut p = Place::new("folders");
    let id = p.create();
    assert_eq!(p.all(&id).len(), 0, "an empty folder has no version yet");
    let try_path = |p: &Place, path: &Path| code(inspect(&p.roots, path.to_str().unwrap()));
    assert_eq!(try_path(&p, &p.project()), "project_exists");
    fs::create_dir(p.project().join("inner")).unwrap();
    assert_eq!(try_path(&p, &p.project().join("inner")), "project_exists");
    assert_eq!(
        try_path(&p, &p.roots.data.join("projects")),
        "folder_too_broad"
    );
    assert_eq!(try_path(&p, &p.dir), "folder_too_broad");
    assert_eq!(try_path(&p, Path::new("/")), "folder_too_broad");
    p.roots.home = Some(p.dir.join("work"));
    fs::create_dir(p.dir.join("work/Documents")).unwrap();
    assert_eq!(
        try_path(&p, &p.dir.join("work/Documents")),
        "folder_too_broad"
    );
    assert_eq!(try_path(&p, &p.dir.join("work/nothing")), "not_found");

    // Taken off the list, the history waits for the folder; the files are not touched.
    p.put("A.SLDPRT", &part(1));
    p.save(&id, "first");
    remove(&p.roots, &id, false).unwrap();
    assert!(list(&p.roots).unwrap().is_empty());
    assert_eq!(code(status(&p.roots, &id)), "project_unknown");
    p.put("A.SLDPRT", &part(2));
    assert_eq!(p.create(), id);
    assert_eq!(p.all(&id).len(), 2);

    // The folder moved.
    let moved = p.dir.join("work/moved");
    fs::rename(p.project(), &moved).unwrap();
    assert!(!list(&p.roots).unwrap()[0].available);
    assert_eq!(code(status(&p.roots, &id)), "project_missing");
    let change = Update {
        name: None,
        automatic: None,
        keep_days: Some(0),
        main: None,
        path: Some(moved.to_string_lossy().into()),
    };
    let project = update(&p.roots, &id, &change).unwrap();
    assert!(project.available && project.entry.keep_days.is_none());
    assert_eq!(status(&p.roots, &id).unwrap().changed, 0);
    remove(&p.roots, &id, true).unwrap();
    assert!(moved.join("A.SLDPRT").exists());
    assert!(!p.roots.data.join("projects").join(&id).exists());
}

#[test]
#[ignore = "the process that open_documents_stop_a_restore starts"]
fn stands_in_for_solidworks() {
    std::thread::sleep(std::time::Duration::from_secs(30));
}

#[test]
fn open_documents_stop_a_restore() {
    use std::os::unix::process::CommandExt;
    let p = Place::new("open");
    p.put("A.SLDPRT", &part(1));
    let id = p.create();
    let v1 = p.all(&id)[0].id.clone();
    p.put("A.SLDPRT", &part(2));
    p.save(&id, "");
    p.put("~$A.SLDPRT", b"ehm\0");
    // A process that looks like SOLIDWORKS to `ps`: called "wine", with the program in its arguments.
    let _alone = PROGRAMS.lock().unwrap();
    let program = p.dir.join("wine");
    // This test program itself: macOS 27 ends a copy of its own /bin/sleep at once.
    fs::copy(std::env::current_exe().unwrap(), &program).unwrap();
    let mut fake = std::process::Command::new(&program)
        .arg0(r"C:\Program Files\SOLIDWORKS\SLDWORKS.exe")
        .args([
            "--ignored",
            "--exact",
            "projects::tests::stands_in_for_solidworks",
        ])
        .stdout(std::process::Stdio::null())
        .spawn()
        .unwrap();
    let blocked = p.restore(&id, &v1, None);
    let open = status(&p.roots, &id).unwrap().open;
    fake.kill().unwrap();
    fake.wait().unwrap();
    let e = blocked.unwrap_err();
    assert_eq!(
        (e.code.as_str(), e.message.as_str()),
        ("files_open", "A.SLDPRT")
    );
    assert_eq!(open, ["A.SLDPRT"]);
    assert_eq!(p.get("A.SLDPRT").unwrap(), part(2));
    // The lock a crash left does not count.
    p.restore(&id, &v1, None).unwrap();
}

#[test]
fn packs_repetition_away() {
    let p = Place::new("pack");
    // A large stream of which each version changes a little.
    let mut body = text(5, 3_000_000);
    let doc = |body: &[u8]| {
        sample(&[
            ("Contents/DisplayLists", body.to_vec()),
            ("Contents/Same", text(6, 500_000)),
        ])
    };
    p.put("A.SLDPRT", &doc(&body));
    let id = p.create();
    let first = history_size(&p.roots, &id).unwrap();
    let mut kept = vec![doc(&body)];
    for i in 0..6 {
        body[1_000 + i * 400_000] = b'#';
        kept.push(doc(&body));
        p.put("A.SLDPRT", kept.last().unwrap());
        p.save(&id, "");
    }
    assert!(
        !compact::run(&p.roots, &id, false).unwrap().packed,
        "too little to do"
    );
    p.put("A.SLDPRT", &doc(&text(8, 100_000)));
    p.rest();
    autosave(&p.roots, &id, "").unwrap().unwrap();
    let out = free_space(&p.roots, &id).unwrap();
    assert!(out.packed && out.after < out.before / 3, "{out:?}");
    assert!(
        out.after < first * 3 / 2,
        "{out:?}, one version takes {first}"
    );
    let all = p.all(&id);
    assert_eq!(all.len(), 7, "the automatic version is gone");
    for (v, content) in all.iter().rev().zip(&kept) {
        assert_eq!(
            &fs::read(file(&p.roots, &id, &v.id, "A.SLDPRT").unwrap()).unwrap(),
            content
        );
    }
    p.fsck(&id);
    // Packing again changes nothing, and saving goes on.
    let again = free_space(&p.roots, &id).unwrap();
    assert!(again.after <= out.after + 8192, "{again:?}");
    p.save(&id, "after");
    p.fsck(&id);
}

#[test]
fn damaged_history_never_reaches_the_project() {
    let p = Place::new("damage");
    p.put("a.txt", b"first");
    let id = p.create();
    let v1 = p.all(&id)[0].id.clone();
    p.put("a.txt", b"second");
    p.save(&id, "");
    let blob = git2::Oid::hash_object(git2::ObjectType::Blob, b"first")
        .unwrap()
        .to_string();
    let object = p
        .roots
        .data
        .join("projects")
        .join(&id)
        .join("history.git/objects")
        .join(&blob[..2])
        .join(&blob[2..]);
    let mut perm = fs::metadata(&object).unwrap().permissions();
    #[allow(clippy::permissions_set_readonly_false)]
    perm.set_readonly(false);
    fs::set_permissions(&object, perm).unwrap();
    fs::write(&object, b"garbage").unwrap();
    assert_eq!(code(p.restore(&id, &v1, None)), "history");
    assert_eq!(p.get("a.txt").unwrap(), b"second");
    assert!(status(&p.roots, &id).unwrap().interrupted.is_none());
}
