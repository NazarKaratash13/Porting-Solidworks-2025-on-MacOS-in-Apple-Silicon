//! Keeps a history small.
//!
//! New objects are single files. Once they add up, they go into a pack, where git stores a stream as its
//! difference from the same stream of another version. Packs grow like the digits of a number: small ones are
//! joined until each is at least twice as large as all smaller ones together, so a large pack is seldom written
//! again. Objects no version refers to (thinned automatic versions, a save that failed) are left out.
//!
//! The pack is written while the project stays usable; only removing what it replaces takes the lock, and by
//! then what is still needed is counted anew.

use super::store::{git, Store};
use super::{lock, store_of};
use crate::state::Roots;
use crate::{CoreError, CoreResult};
use git2::{ObjectType, Oid};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};

const LOOSE_BYTES: u64 = 32 << 20;
const LOOSE_COUNT: usize = 3000;

#[derive(Debug, Serialize)]
pub struct Outcome {
    pub before: u64,
    pub after: u64,
    /// False when there was too little to do.
    pub packed: bool,
}

struct Pack {
    /// Without extension.
    path: PathBuf,
    size: u64,
    ids: Vec<Oid>,
}

/// `all`: every pack is written again, however long it takes ("Free up space").
pub fn run(roots: &Roots, id: &str, all: bool) -> CoreResult<Outcome> {
    let (home, store) = store_of(roots, id)?;
    // One clean-up at a time.
    let _turn = lock(&home.join("compact.lock"))?;
    let objects = store.repo.path().join("objects");
    let before = crate::fsx::disk_usage(&objects);
    let loose = loose_objects(&objects)?;
    let mut packs = packs(&objects)?;
    packs.sort_by_key(|p| p.size);
    let loose_bytes: u64 = loose.iter().map(|(_, _, n)| n).sum();
    if !all && loose_bytes < LOOSE_BYTES && loose.len() < LOOSE_COUNT {
        let after = before;
        return Ok(Outcome {
            before,
            after,
            packed: false,
        });
    }
    let mut join = if all { packs.len() } else { 0 };
    if !all {
        // The largest pack that is not twice as large as everything below it, and all below it.
        let mut below = loose_bytes;
        for (i, p) in packs.iter().enumerate() {
            if p.size < 2 * below {
                join = i + 1;
            }
            below += p.size;
        }
    }
    let joined = &packs[..join];
    let names = reachable(&store)?;
    let mut chosen: HashSet<Oid> = loose.iter().map(|(id, _, _)| *id).collect();
    chosen.extend(joined.iter().flat_map(|p| p.ids.iter().copied()));
    chosen.retain(|id| names.contains_key(id));
    super::need_space(
        &objects,
        loose_bytes + joined.iter().map(|p| p.size).sum::<u64>(),
    )?;

    let mut new = None;
    if !chosen.is_empty() {
        let mut builder = store.repo.packbuilder().map_err(git)?;
        builder.set_threads(2);
        let mut order: Vec<&Oid> = chosen.iter().collect();
        order.sort();
        for id in order {
            builder
                .insert_object(*id, names[id].as_deref())
                .map_err(git)?;
        }
        // Writing indexes the pack, which works out every difference and checks every id.
        builder.write(&objects.join("pack"), 0o444).map_err(git)?;
        let name = builder.name().unwrap_or_default().to_string();
        let path = objects.join("pack").join(format!("pack-{name}"));
        for ext in ["pack", "idx"] {
            std::fs::File::open(path.with_extension(ext))
                .and_then(|f| f.sync_all())
                .map_err(|e| CoreError::io("pack", e))?;
        }
        let ids = pack_ids(&path.with_extension("idx"))?;
        let inside: HashSet<Oid> = ids.into_iter().collect();
        if !chosen.is_subset(&inside) {
            return Err(CoreError::new("history", "the new pack is incomplete"));
        }
        new = Some((path, inside));
    }

    let _lock = lock(&home.join("lock"))?;
    // Versions may have come and gone while the pack was written.
    let (_, store) = store_of(roots, id)?;
    let needed = reachable(&store)?;
    let has = |id: &Oid| new.as_ref().is_some_and(|(_, inside)| inside.contains(id));
    for (id, path, _) in loose_objects(&objects)? {
        if has(&id) || !needed.contains_key(&id) {
            let _ = std::fs::remove_file(path);
        }
    }
    for p in joined {
        // The same objects give the same name: then the pack was replaced by itself.
        let same = new.as_ref().is_some_and(|(path, _)| *path == p.path);
        if !same && p.ids.iter().all(|id| has(id) || !needed.contains_key(id)) {
            for ext in ["idx", "pack", "rev"] {
                let _ = std::fs::remove_file(p.path.with_extension(ext));
            }
        }
    }
    let after = crate::fsx::disk_usage(&objects);
    Ok(Outcome {
        before,
        after,
        packed: true,
    })
}

/// Every object the versions need. Blobs come with a name that is the same for the same stream of the same
/// file in every version: git looks for differences among objects with equal names.
fn reachable(store: &Store) -> CoreResult<HashMap<Oid, Option<String>>> {
    fn walk(
        store: &Store,
        id: Oid,
        path: &str,
        out: &mut HashMap<Oid, Option<String>>,
    ) -> CoreResult<()> {
        if out.contains_key(&id) {
            return Ok(());
        }
        let tree = store.repo.find_tree(id).map_err(git)?;
        out.insert(id, Some(short(path)));
        for e in tree.iter() {
            let path = format!("{path}/{}", String::from_utf8_lossy(e.name_bytes()));
            match e.kind() {
                Some(ObjectType::Tree) => walk(store, e.id(), &path, out)?,
                Some(ObjectType::Blob) => {
                    out.entry(e.id()).or_insert_with(|| Some(short(&path)));
                }
                _ => {}
            }
        }
        Ok(())
    }
    // Git's own hash of a name looks at its last 16 letters only.
    fn short(path: &str) -> String {
        let digest = Sha256::digest(path);
        digest[..8].iter().map(|b| format!("{b:02x}")).collect()
    }
    let mut out = HashMap::new();
    let mut revisions = store.repo.revwalk().map_err(git)?;
    for r in store.repo.references().map_err(git)? {
        let r = r.map_err(git)?;
        revisions
            .push(r.peel_to_commit().map_err(git)?.id())
            .map_err(git)?;
    }
    for id in revisions {
        let id = id.map_err(git)?;
        let commit = store.repo.find_commit(id).map_err(git)?;
        out.insert(id, None);
        walk(store, commit.tree_id(), "", &mut out)?;
    }
    Ok(out)
}

/// (id, file, bytes) of objects that are files of their own.
fn loose_objects(objects: &Path) -> CoreResult<Vec<(Oid, PathBuf, u64)>> {
    let fail = |e| CoreError::io("history", e);
    let mut out = Vec::new();
    for dir in std::fs::read_dir(objects).map_err(fail)? {
        let dir = dir.map_err(fail)?;
        let head = dir.file_name().to_string_lossy().to_string();
        if head.len() != 2 {
            continue;
        }
        for file in std::fs::read_dir(dir.path()).map_err(fail)? {
            let file = file.map_err(fail)?;
            let name = format!("{head}{}", file.file_name().to_string_lossy());
            if let (40, Ok(id)) = (name.len(), Oid::from_str(&name)) {
                out.push((id, file.path(), file.metadata().map_err(fail)?.len()));
            }
        }
    }
    Ok(out)
}

fn packs(objects: &Path) -> CoreResult<Vec<Pack>> {
    let mut out = Vec::new();
    for file in std::fs::read_dir(objects.join("pack"))
        .into_iter()
        .flatten()
        .flatten()
    {
        let path = file.path();
        if path.extension().is_some_and(|e| e == "idx") {
            let size = std::fs::metadata(path.with_extension("pack"))
                .map_err(|e| CoreError::io("pack", e))?
                .len();
            out.push(Pack {
                ids: pack_ids(&path)?,
                path: path.with_extension(""),
                size,
            });
        }
    }
    Ok(out)
}

/// The ids in a pack index (version 2: a mark, 256 running counts, the ids in order).
fn pack_ids(index: &Path) -> CoreResult<Vec<Oid>> {
    let bad = || CoreError::new("history", "a pack index is damaged");
    let data = std::fs::read(index).map_err(|e| CoreError::io("pack index", e))?;
    if data.get(..8) != Some(&[0xff, b't', b'O', b'c', 0, 0, 0, 2]) {
        return Err(bad());
    }
    let last = data.get(8 + 255 * 4..8 + 256 * 4).ok_or_else(bad)?;
    let count = u32::from_be_bytes([last[0], last[1], last[2], last[3]]) as usize;
    let ids = data
        .get(8 + 256 * 4..8 + 256 * 4 + count * 20)
        .ok_or_else(bad)?;
    ids.chunks_exact(20)
        .map(|c| Oid::from_bytes(c).map_err(git))
        .collect()
}
