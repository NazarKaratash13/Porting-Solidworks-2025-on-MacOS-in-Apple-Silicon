//! The Wine tree of a release: the user's signed MetalSharp Wine with the modules the port has rebuilt.
//!
//! launch.py makes and uses the same tree (`release_runtime`), so names, checks and the key of the cache
//! folder have to agree with it; src/launch_parity.rs compares them.
use crate::fail::{other, At, Fail, Result};
use crate::files::{
    lexists, list, name, read_json, remove_tree, resolve, resolve_existing, text, TempFolder,
};
use crate::run::{checked, run, to_stderr};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::Read;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

pub const UNIX_MODULES: &str = "lib/wine/aarch64-unix";
pub const SERVER: &str = "MacOS/wineserver";
/// (file in Contents, file in a release package, key of its checksums in the manifest)
pub const MODULES: [(&str, &str, &str); 6] = [
    ("lib/wine/aarch64-unix/winemac.so", "winemac.so", "winemac"),
    ("lib/wine/aarch64-unix/win32u.so", "win32u.so", "win32u"),
    ("lib/wine/aarch64-unix/ntdll.so", "ntdll.so", "ntdll"),
    (SERVER, "wineserver", "wineserver"),
    (
        "lib/wine/aarch64-windows/mshtml.dll",
        "mshtml.dll",
        "mshtml",
    ),
    (
        "lib/wine/aarch64-windows/user32.dll",
        "user32.dll",
        "user32",
    ),
];
/// Rebuilt only by newer releases; a package whose manifest lacks the module keeps the signed one.
pub const OPTIONAL_MODULES: [(&str, &str, &str); 3] = [
    (
        "lib/wine/aarch64-windows/ntdll.dll",
        "ntdll.dll",
        "ntdll_pe",
    ),
    (
        "lib/wine/aarch64-windows/windowscodecs.dll",
        "windowscodecs.dll",
        "windowscodecs",
    ),
    (
        "lib/wine/aarch64-windows/kernelbase.dll",
        "kernelbase.dll",
        "kernelbase",
    ),
];
/// Copied, not linked, in a tree: Wine finds its modules next to the real path of ntdll.so, and the loader
/// and the bundle seal belong together.
pub const TREE_COPIES: [&str; 6] = [
    "MacOS/wine",
    "Info.plist",
    "embedded.provisionprofile",
    "CodeResources",
    "_CodeSignature",
    UNIX_MODULES,
];
pub const OVERLAY: [&str; 6] = [
    "aarch64-unix/cadmetalgl.so",
    "aarch64-unix/libcadmetalgl.dylib",
    "aarch64-windows/cadmetalgl.dll",
    "aarch64-windows/opengl32.dll",
    "i386-windows/cadmetalgl.dll",
    "i386-windows/opengl32.dll",
];

/// A Wine loader that tests use instead of a release (only in debug builds).
#[cfg(debug_assertions)]
fn test_wine() -> Option<PathBuf> {
    std::env::var_os("SW_SETUP_TEST_WINE").map(PathBuf::from)
}

#[cfg(not(debug_assertions))]
fn test_wine() -> Option<PathBuf> {
    None
}

pub fn hex(digest: impl AsRef<[u8]>) -> String {
    digest
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

pub fn digest(path: &Path) -> Result<String> {
    let mut file = File::open(path).at(path)?;
    let (mut hash, mut buffer) = (Sha256::new(), vec![0; 1 << 20]);
    loop {
        match file.read(&mut buffer).at(path)? {
            0 => return Ok(hex(hash.finalize())),
            n => hash.update(&buffer[..n]),
        }
    }
}

fn sum<'a>(manifest: &'a Value, key: &str) -> Result<&'a str> {
    manifest[key]
        .as_str()
        .ok_or_else(|| Fail::Other(format!("The release manifest lacks {key}")))
}

pub type Module = (&'static str, &'static str, &'static str);

pub fn release_modules(manifest: &Value) -> Vec<Module> {
    let more = OPTIONAL_MODULES
        .into_iter()
        .filter(|(_, _, key)| !manifest[format!("{key}_sha256")].is_null());
    MODULES.into_iter().chain(more).collect()
}

/// The tree is named after the modules in it and the runtime it links to.
pub fn tree_key(manifest: &Value, modules: &[Module], stock: &Path) -> Result<String> {
    let mut hash = Sha256::new();
    for (_, _, key) in modules {
        hash.update(sum(manifest, &format!("{key}_sha256"))?);
    }
    hash.update(text(stock));
    Ok(hex(hash.finalize())[..16].to_string())
}

fn copy_item(source: &Path, target: &Path) -> Result<()> {
    let copy = |options: &[&str]| {
        let mut command = Command::new("/bin/cp");
        command
            .args(options)
            .arg(source)
            .arg(target)
            .stdout(Stdio::null());
        command
    };
    // On APFS a clone, which takes no space.
    if !run(copy(&["-c", "-R", "-p"]).stderr(Stdio::null()), None)?.success() {
        remove_tree(target, false)?;
        checked(copy(&["-R", "-p"]).stderr(to_stderr()?), None)?;
    }
    Ok(())
}

fn populate(stock: &Path, output: &Path, folder: &Path, replaced: &[Module]) -> Result<()> {
    let made = output.join(folder);
    fs::create_dir_all(&made).at(&made)?;
    for item in list(&stock.join(folder))? {
        let path = folder.join(name(&item));
        let target = output.join(&path);
        let holds = |leaf: &str| Path::new(leaf) != path && Path::new(leaf).starts_with(&path);
        let link = fs::read_link(&item).ok().filter(|link| !link.is_absolute());
        if TREE_COPIES.iter().any(|copy| Path::new(copy) == path) {
            copy_item(&item, &target)?;
        } else if TREE_COPIES.iter().any(|copy| holds(copy))
            || replaced.iter().any(|(leaf, ..)| holds(leaf))
        {
            populate(stock, output, &path, replaced)?;
        } else {
            symlink(link.as_deref().unwrap_or(&item), &target).at(&target)?;
        }
    }
    Ok(())
}

/// The tree of the user's signed runtime with the release's rebuilt modules, made once in `cache`. The
/// release was built against the pinned runtime: every module it replaces must match the manifest.
pub fn release_tree(
    version: &Path,
    manifest: &Value,
    stock: &Path,
    cache: &Path,
) -> Result<PathBuf> {
    let modules = release_modules(manifest);
    for (path, package, key) in &modules {
        if digest(&stock.join(path))? != sum(manifest, &format!("stock_{key}_sha256"))? {
            return other(format!(
                "The Wine runtime is not the pinned MetalSharp Wine build ({package} differs)"
            ));
        }
        if digest(&version.join(package))? != sum(manifest, &format!("{key}_sha256"))? {
            return other(format!("{package} differs from the release checksum"));
        }
    }
    let place = cache.join(format!("wine-{}", tree_key(manifest, &modules, stock)?));
    let tree = place.join("MetalSharp-Wine.app");
    if tree.is_dir() {
        return Ok(tree);
    }
    fs::create_dir_all(cache).at(cache)?;
    let temp = TempFolder::new(cache, ".tree-").at(cache)?;
    let output = temp.0.join("MetalSharp-Wine.app/Contents");
    populate(stock, &output, Path::new(""), &modules)?;
    for (path, package, _) in &modules {
        let target = output.join(path);
        fs::remove_file(&target).at(&target)?;
        fs::copy(version.join(package), &target).at(&target)?;
    }
    fs::create_dir_all(&place).at(&place)?;
    fs::rename(temp.0.join("MetalSharp-Wine.app"), &tree).at(&tree)?;
    drop(temp);
    for other in list(cache)?
        .into_iter()
        .filter(|path| name(path).starts_with("wine-"))
    {
        // A tree of a runtime that was moved or deleted only has broken links.
        let contents = crate::files::list_readable(&other.join("MetalSharp-Wine.app/Contents"));
        if contents
            .iter()
            .any(|item| item.is_symlink() && !item.exists())
        {
            remove_tree(&other, false)?;
        }
    }
    Ok(tree)
}

fn names(folder: &Path) -> Result<BTreeSet<String>> {
    Ok(list(folder)?.iter().map(|path| name(path)).collect())
}

/// Compares a tree with the signed Wine: only the modules in `replaced` may differ.
pub fn check_tree(app: &Path, stock: &Path, folder: &Path, replaced: &[Module]) -> Result<()> {
    let found = names(&app.join(folder))?;
    if found != names(&stock.join(folder))? {
        return other(format!(
            "The Wine tree lists other files than the signed app in {}",
            folder.display()
        ));
    }
    for name in found {
        let path = folder.join(name);
        if replaced
            .iter()
            .any(|(module, ..)| Path::new(module) == path)
        {
            continue;
        }
        let (item, original) = (app.join(&path), stock.join(&path));
        if let Ok(link) = fs::read_link(&item) {
            // Relative links (bin -> MacOS) stay relative and resolve inside the tree.
            let same = match fs::read_link(&original) {
                Ok(expected) if !expected.is_absolute() => link == expected,
                _ => resolve(&item) == resolve(&original),
            };
            if !same {
                return other(format!("The Wine tree links {} elsewhere", path.display()));
            }
        } else if item.is_dir() {
            check_tree(app, stock, &path, replaced)?;
        } else if digest(&item)? != digest(&original)? {
            return other(format!(
                "Wine component differs from the signed control: {}",
                path.display()
            ));
        }
    }
    Ok(())
}

fn verify_signature(path: &Path) -> Result<()> {
    checked(
        Command::new("/usr/bin/codesign")
            .args(["--verify", "--strict"])
            .arg(path)
            .stdout(to_stderr()?),
        None,
    )
}

/// The Wine loader of a CADNativeUI release, checked against its manifest and the signed runtime. A
/// laboratory version directory holds the whole tree; a release package holds the modules, and the tree is
/// made from the user's runtime in `cache`.
pub fn release_runtime(version: &Path, stock: &Path, cache: &Path) -> Result<PathBuf> {
    if let Some(wine) = test_wine() {
        return Ok(wine);
    }
    let version = resolve_existing(version)?;
    let manifest = read_json(&version.join("runtime-manifest.json"))?;
    let app = if version.join("MetalSharp-Wine.app").is_dir() {
        version.join("MetalSharp-Wine.app/Contents")
    } else {
        release_tree(&version, &manifest, stock, cache)?.join("Contents")
    };
    let modules = release_modules(&manifest);
    for (path, package, key) in &modules {
        if digest(&stock.join(path))? != sum(&manifest, &format!("stock_{key}_sha256"))?
            || digest(&app.join(path))? != sum(&manifest, &format!("{key}_sha256"))?
        {
            return other(format!(
                "{package} differs from the CADNativeUI release build"
            ));
        }
    }
    if digest(&version.join("cadnativeui_bridge.exe"))? != sum(&manifest, "bridge_sha256")? {
        return other("The CADNativeUI bridge differs from its release checksum");
    }
    // A release without design tables has no SwBridge.exe.
    if !manifest["com_bridge_sha256"].is_null()
        && digest(&version.join("SwBridge.exe"))? != sum(&manifest, "com_bridge_sha256")?
    {
        return other("SwBridge.exe differs from its release checksum");
    }
    check_tree(&app, stock, Path::new(""), &modules)?;
    let wine = app.join("MacOS/wine");
    if lexists(&wine) && (wine.is_symlink() || !wine.is_file()) || !lexists(&wine) {
        return other("The Wine tree must hold its own Contents/MacOS/wine");
    }
    // The outer bundle seal lists the signed module, so only the nested bundle and the rebuilt native
    // modules are checked with codesign.
    verify_signature(&app.join(UNIX_MODULES).join("wine.app"))?;
    for (path, ..) in modules
        .iter()
        .filter(|(path, ..)| path.ends_with(".so") || *path == SERVER)
    {
        verify_signature(&app.join(path))?;
    }
    Ok(wine)
}

fn read_hashes(overlay: &Path) -> Result<BTreeMap<String, String>> {
    let sums = overlay.join("SHA256SUMS");
    if sums.is_file() {
        let lines = fs::read_to_string(&sums).at(&sums)?;
        return Ok(lines
            .lines()
            .filter_map(|line| line.trim_start().split_once(char::is_whitespace))
            .map(|(hash, name)| {
                let name = name.trim_start();
                (
                    name.strip_prefix("./").unwrap_or(name).to_string(),
                    hash.to_string(),
                )
            })
            .collect());
    }
    let manifest = read_json(&overlay.join("manifest.json"))?;
    let pairs = manifest.as_object().into_iter().flatten();
    Ok(pairs
        .map(|(name, hash)| (name.clone(), hash.as_str().unwrap_or_default().to_string()))
        .collect())
}

/// The CADMetalGL files, exactly as the release describes them.
pub fn verify_overlay(overlay: &Path) -> Result<()> {
    let hashes = read_hashes(overlay)?;
    if !hashes.keys().map(String::as_str).eq(OVERLAY) {
        return other("The overlay manifest does not describe the six expected files");
    }
    for (name, hash) in &hashes {
        let item = overlay.join(name);
        if !item.is_file() || resolve(&item) != item || &digest(&item)? != hash {
            return other(format!("Overlay failed integrity check: {name}"));
        }
    }
    if test_wine().is_some() {
        return Ok(()); // the files of a test are not Mach-O
    }
    for name in OVERLAY
        .iter()
        .filter(|name| name.starts_with("aarch64-unix/"))
    {
        let item = overlay.join(name);
        checked(
            Command::new("/usr/bin/lipo")
                .args(["-verify_arch", "arm64"])
                .arg(&item)
                .stdout(to_stderr()?),
            None,
        )?;
        verify_signature(&item)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn put(path: &Path, data: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, data).unwrap();
    }

    /// A small signed runtime and a release package that replaces its modules.
    fn fixture(root: &Path) -> (PathBuf, PathBuf, Value) {
        let (stock, version) = (root.join("Signed.app/Contents"), root.join("release"));
        let mut manifest = json!({});
        for (path, package, key) in MODULES.into_iter().chain(OPTIONAL_MODULES) {
            put(&stock.join(path), &format!("signed {key}"));
            put(&version.join(package), &format!("rebuilt {key}"));
            manifest[format!("stock_{key}_sha256")] = digest(&stock.join(path)).unwrap().into();
            manifest[format!("{key}_sha256")] = digest(&version.join(package)).unwrap().into();
        }
        put(&stock.join("MacOS/wine"), "loader");
        put(&stock.join("Info.plist"), "plist");
        put(&stock.join("lib/wine/aarch64-unix/wine.app/wine"), "nested");
        put(
            &stock.join("lib/wine/aarch64-windows/kernel32.dll"),
            "kernel32",
        );
        put(&stock.join("share/wine/wine.inf"), "inf");
        symlink("MacOS", stock.join("bin")).unwrap();
        (stock, version, manifest)
    }

    #[test]
    fn a_tree_holds_the_rebuilt_modules_and_links_the_rest() {
        let temp = TempFolder::new(&resolve(&std::env::temp_dir()), "tree-").unwrap();
        let (stock, version, manifest) = fixture(&temp.0);
        let cache = temp.0.join("cache");
        fs::create_dir_all(cache.join("wine-old/MetalSharp-Wine.app/Contents")).unwrap();
        symlink(
            "/no/such/runtime",
            cache.join("wine-old/MetalSharp-Wine.app/Contents/lib"),
        )
        .unwrap();
        let tree = release_tree(&version, &manifest, &stock, &cache).unwrap();
        let app = tree.join("Contents");
        let modules = release_modules(&manifest);
        check_tree(&app, &stock, Path::new(""), &modules).unwrap();
        for (path, _, key) in &modules {
            assert_eq!(
                fs::read_to_string(app.join(path)).unwrap(),
                format!("rebuilt {key}")
            );
            assert_eq!(
                fs::read_to_string(stock.join(path)).unwrap(),
                format!("signed {key}")
            );
        }
        assert!(!app.join("MacOS/wine").is_symlink() && app.join("share").is_symlink());
        assert_eq!(fs::read_link(app.join("bin")).unwrap(), Path::new("MacOS"));
        assert!(
            !cache.join("wine-old").exists(),
            "a tree with broken links stays"
        );
        assert_eq!(list(&cache).unwrap().len(), 1);
        assert_eq!(
            release_tree(&version, &manifest, &stock, &cache).unwrap(),
            tree
        );

        fs::write(app.join("MacOS/wine"), "changed").unwrap();
        assert!(check_tree(&app, &stock, Path::new(""), &modules).is_err());
        fs::write(app.join("MacOS/wine"), "loader").unwrap();
        fs::write(app.join("MacOS/extra"), "").unwrap();
        assert!(check_tree(&app, &stock, Path::new(""), &modules).is_err());
    }

    #[test]
    fn another_runtime_or_a_damaged_package_is_refused() {
        let temp = TempFolder::new(&resolve(&std::env::temp_dir()), "tree-").unwrap();
        let (stock, version, manifest) = fixture(&temp.0);
        let cache = temp.0.join("cache");
        fs::write(version.join("winemac.so"), "damaged").unwrap();
        assert!(release_tree(&version, &manifest, &stock, &cache)
            .unwrap_err()
            .message()
            .contains("checksum"));
        fs::write(stock.join(SERVER), "another build").unwrap();
        fs::write(version.join("winemac.so"), "rebuilt winemac").unwrap();
        assert!(release_tree(&version, &manifest, &stock, &cache)
            .unwrap_err()
            .message()
            .contains("pinned"));
        assert!(!cache.exists());
    }
}
