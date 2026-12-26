//! launch.py starts SOLIDWORKS in the Wine trees that this helper also makes, with the same CADMetalGL
//! settings. What the two have in common is compared here, so that neither changes alone.
use crate::files::{resolve, write_json, TempFolder};
use crate::{runtime, wine};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::process::Command;

const SCRIPT: &str = r#"
import json, sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import launch
root = Path(sys.argv[2])
manifest = json.loads((root / "manifest.json").read_text())
tree = launch.release_tree(root / "version", manifest, root / "stock", root / "cache")
def modules(names):
    return {str(launch.module_path(name)): [Path(name).name, key] for name, key in names.items()}
print(json.dumps({"flags": launch.FLAGS, "overlay": sorted(launch.OVERLAY),
                  "copies": sorted(map(str, launch.TREE_COPIES)), "tree": str(tree),
                  "modules": modules(launch.RELEASE_MODULES),
                  "optional": modules(launch.OPTIONAL_RELEASE_MODULES)}))
"#;

fn modules(of: &[runtime::Module]) -> Value {
    let map: BTreeMap<_, _> = of
        .iter()
        .map(|(path, package, key)| (*path, [*package, *key]))
        .collect();
    json!(map)
}

fn sorted(names: &[&str]) -> Value {
    json!(names.iter().collect::<BTreeSet<_>>())
}

#[test]
fn agrees_with_launch_py() {
    let engine = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
    if Command::new("python3").arg("--version").output().is_err() {
        eprintln!("SKIPPED: python3 is not installed");
        return;
    }
    let temp = TempFolder::new(&resolve(&std::env::temp_dir()), "ключ parity-").unwrap();
    let root = &temp.0;
    let put = |path: &Path, data: &str| {
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, data).unwrap();
    };
    let mut manifest = json!({});
    let all: Vec<_> = runtime::MODULES
        .into_iter()
        .chain(runtime::OPTIONAL_MODULES)
        .collect();
    for (path, package, key) in &all {
        let (stock, rebuilt) = (
            root.join("stock").join(path),
            root.join("version").join(package),
        );
        put(&stock, &format!("stock {key}"));
        put(&rebuilt, &format!("rebuilt {key}"));
        manifest[format!("stock_{key}_sha256")] = runtime::digest(&stock).unwrap().into();
        manifest[format!("{key}_sha256")] = runtime::digest(&rebuilt).unwrap().into();
    }
    put(&root.join("stock/MacOS/wine"), "loader");
    put(&root.join("stock/Info.plist"), "plist");
    write_json(&root.join("manifest.json"), &manifest).unwrap();

    let output = Command::new("python3")
        .args(["-c", SCRIPT])
        .args([engine, root])
        .output()
        .unwrap();
    let errors = String::from_utf8_lossy(&output.stderr);
    assert!(output.status.success(), "{errors}");
    let python: Value = serde_json::from_slice(&output.stdout).unwrap();
    let flags: BTreeMap<_, _> = wine::FLAGS.into_iter().collect();
    assert_eq!(python["flags"], json!(flags));
    assert_eq!(python["overlay"], sorted(&runtime::OVERLAY));
    assert_eq!(python["copies"], sorted(&runtime::TREE_COPIES));
    assert_eq!(python["modules"], modules(&runtime::MODULES));
    assert_eq!(python["optional"], modules(&runtime::OPTIONAL_MODULES));

    // The same place for the same release, and the same tree in it.
    let made = root.join("cache");
    let ours = root.join("ours");
    let tree = |cache: &Path| {
        runtime::release_tree(&root.join("version"), &manifest, &root.join("stock"), cache).unwrap()
    };
    assert_eq!(python["tree"], json!(tree(&made)));
    let own = tree(&ours);
    let list = |tree: &Path| {
        let mut found = BTreeMap::new();
        crate::files::walk(tree, &mut |path, state| {
            let item = tree.join(path);
            let kind = if state.is_symlink() {
                format!("link {}", std::fs::read_link(item).unwrap().display())
            } else if state.is_dir() {
                "folder".into()
            } else {
                std::fs::read_to_string(item).unwrap()
            };
            found.insert(path.to_path_buf(), kind);
            Ok(())
        })
        .unwrap();
        found
    };
    let expected = list(Path::new(python["tree"].as_str().unwrap()));
    assert!(expected.len() > 10);
    assert_eq!(list(&own), expected);
}
