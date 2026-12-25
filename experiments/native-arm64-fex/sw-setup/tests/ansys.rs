//! ANSYS media: what is refused, the space budget, and what the native runner is given.
mod common;
use common::{script, zip, Answer, Lab};
use serde_json::json;
use std::fs::{self, File};

const KIT: [&str; 5] = [
    "setup.exe",
    "instcore/relinfo.xml",
    "instcore/winx64.7z",
    "manifest/winx64/student.xml",
    "student/winx64.7z",
];

fn lab() -> Lab {
    let lab = Lab::new();
    let runner = "#!/bin/sh\n[ \"$1\" = status ] && { echo 1; exit 0; }\n\
                  { printf '%s\\n' \"$@\"; echo \"LANG=$LANG\"; cd \"$4\" 2>/dev/null && find . -type f | sort; } \
                  > \"$FAKE/runner\"\nexit ${FAKE_STATUS:-0}\n";
    script(&lab.path("runner.sh"), runner);
    lab
}

fn archive(lab: &Lab, names: &[&str]) {
    let files: Vec<_> = names.iter().map(|name| (*name, &b"fixture"[..])).collect();
    lab.put("kit.zip", zip(&files));
}

fn call(lab: &Lab, action: &str, more: &[&str]) -> Answer {
    let mut args = vec![action.to_string()];
    for (option, value) in [
        ("--root", "ANSYS"),
        ("--runner", "runner.sh"),
        ("--runtime", "Wine.app"),
        ("--archive", "kit.zip"),
    ] {
        args.extend([option.to_string(), lab.arg(value)]);
    }
    args.extend(more.iter().map(|arg| arg.to_string()));
    lab.run("ansys", &args)
}

#[track_caller]
fn refused(answer: &Answer, text: &str) {
    let error = answer.last()["error"].as_str().unwrap_or_default();
    assert!(
        answer.code == Some(1) && error.contains(text),
        "expected {text}: {answer:?}"
    );
}

fn media(lab: &Lab) -> usize {
    let items = fs::read_dir(lab.path("ANSYS")).unwrap().flatten();
    items
        .filter(|item| {
            item.file_name()
                .to_string_lossy()
                .starts_with("setup-media-")
        })
        .count()
}

#[test]
fn an_archive_with_an_odd_name_is_refused() {
    let lab = lab();
    for name in [
        "../setup.exe",
        "a/../setup.exe",
        "/setup.exe",
        "C:setup.exe",
        "a\\b",
        "a//b",
        "SETUP.EXE",
        "setup.exe",
        "setup.exe/child",
        "student/winx64.7z/a/b",
    ] {
        let mut names = KIT.to_vec();
        names.push(name);
        archive(&lab, &names);
        assert_eq!(call(&lab, "inspect", &[]).code, Some(1), "{name}");
    }
}

#[test]
fn an_incomplete_archive_is_refused() {
    let lab = lab();
    for (omitted, text) in [
        ("setup.exe", "Missing: setup.exe"),
        ("instcore/winx64.7z", "instcore"),
        ("manifest/winx64/student.xml", "manifest"),
        ("student/winx64.7z", "product archives"),
    ] {
        archive(
            &lab,
            &KIT.into_iter()
                .filter(|name| *name != omitted)
                .collect::<Vec<_>>(),
        );
        refused(&call(&lab, "inspect", &[]), text);
    }
    lab.put("kit.zip", "not an archive");
    assert_eq!(call(&lab, "inspect", &[]).code, Some(1));
}

#[test]
fn any_edition_is_accepted() {
    let lab = lab();
    let mut names = KIT[..3].to_vec();
    names.extend([
        "manifest/winx64/academic_research.xml",
        "mechanical/WINX64.7z",
        "fluent/WINX64.7z",
    ]);
    archive(&lab, &names);
    let answer = call(&lab, "inspect", &[]);
    assert_eq!(answer.code, Some(0));
    assert_eq!(answer.last()["required"], 60_000_000_000u64 + 6 * 7);
    assert_eq!(answer.last()["probeRequired"], 4_000_000_000u64 + 4 * 7);
}

#[test]
fn the_preview_gets_only_the_setup_itself() {
    let lab = lab();
    let mut names = KIT.to_vec();
    names.extend(["util/7zip/7z.exe", "fluidsone/WINX64.7z"]);
    archive(&lab, &names);
    let answer = call(&lab, "probe", &["--locale", "ru_RU"]);
    assert_eq!((answer.code, answer.last()), (Some(0), &json!({})));
    let seen = lab.read("runner");
    let lines: Vec<_> = seen.lines().collect();
    assert_eq!(
        lines[..3],
        ["probe", &lab.arg("ANSYS/wizard"), &lab.arg("Wine.app")]
    );
    assert_eq!(lines[5], lab.arg("ANSYS/session.log"));
    let expected = [
        "LANG=ru_RU.UTF-8",
        "./instcore/relinfo.xml",
        "./instcore/winx64.7z",
        "./manifest/winx64/student.xml",
        "./setup.exe",
        "./util/7zip/7z.exe",
    ];
    assert_eq!(lines[6..], expected);
    assert_eq!(media(&lab), 0);
}

#[test]
fn a_failed_runner_keeps_the_media_it_may_still_use() {
    let mut lab = lab();
    archive(&lab, &KIT);
    lab.env.push(("FAKE_STATUS", "1".into()));
    refused(&call(&lab, "probe", &[]), "See the session log");
    assert_eq!(media(&lab), 1);
}

#[test]
fn a_damaged_archive_leaves_no_media() {
    let lab = lab();
    archive(&lab, &KIT);
    let mut data = fs::read(lab.path("kit.zip")).unwrap();
    data[30 + "setup.exe".len()] ^= 1;
    lab.put("kit.zip", data);
    assert_eq!(call(&lab, "probe", &[]).code, Some(1));
    assert_eq!(media(&lab), 0);
    assert_eq!(lab.read("runner"), "");
}

#[test]
fn an_installation_stays_within_the_budget() {
    let lab = lab();
    archive(&lab, &KIT);
    fs::create_dir(lab.path("ANSYS")).unwrap();
    let (root, inner) = (lab.root.to_str().unwrap().to_string(), lab.arg("ANSYS"));
    let budget = [
        "--limit",
        "5000000000",
        "--budget-root",
        &root,
        "--budget-root",
        &inner,
    ];
    let answer = call(&lab, "inspect", &budget);
    let room = answer.last()["available"].as_u64().unwrap();
    assert!(room > 4_100_000_000 && room < 5_000_000_000, "{answer:?}");
    refused(&call(&lab, "install", &budget), "storage budget");
    assert_eq!(media(&lab), 0);
    assert!(!lab.path("ANSYS/student").exists());
}

#[test]
fn one_operation_at_a_time_and_the_state() {
    let lab = lab();
    archive(&lab, &KIT);
    assert_eq!(
        call(&lab, "status", &[]).last(),
        &json!({"installed": true})
    );
    assert_eq!(call(&lab, "run", &[]).last(), &json!({}));
    let expected = format!(
        "run\n{}\n{}\n\n0\n",
        lab.arg("ANSYS/student"),
        lab.arg("Wine.app")
    );
    assert!(lab.read("runner").starts_with(&expected));
    let held = File::create(lab.path("ANSYS/.operation.lock")).unwrap();
    held.lock().unwrap();
    refused(&call(&lab, "run", &[]), "already running");
    refused(
        &call(&lab, "status", &["--locale", "ru; rm -rf"]),
        "Unsupported locale",
    );
    assert_eq!(call(&lab, "eject", &[]).code, Some(2));
}
