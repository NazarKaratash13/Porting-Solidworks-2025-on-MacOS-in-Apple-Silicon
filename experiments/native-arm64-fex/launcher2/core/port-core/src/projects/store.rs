//! The history of one project: a bare git repository. Numbered versions are the commits of its branch; automatic
//! ones hang beside it as `refs/auto/<time>`, so they can be dropped without rewriting history. Comments
//! edited later, notes and the release mark are git notes (`refs/notes/launcher`).

use super::document;
use crate::{CoreError, CoreResult};
use git2::{
    Commit, FileMode, ObjectType, Oid, Repository, RepositoryInitOptions, Signature, Sort, Tree,
    TreeEntry,
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::io::Write;
use std::path::Path;
use std::sync::Once;

const BRANCH: &str = "refs/heads/main";
const AUTO: &str = "refs/auto/";
const NOTES: &str = "refs/notes/launcher";
const EXECUTABLE: i32 = 0o100755;
const REGULAR: i32 = 0o100644;

pub fn git(e: git2::Error) -> CoreError {
    CoreError::new("history", e.message().to_string())
}

/// The content of a file. Two are equal when the files are, however each is stored.
#[derive(Debug, Clone, Copy, Eq)]
pub struct Blob {
    /// Git's id of the whole file.
    pub id: Oid,
    pub executable: bool,
    /// A document kept as a folder of its streams: that folder and the size of the file. See [`document`].
    pub packed: Option<(Oid, u64)>,
}

impl Blob {
    pub fn new(id: Oid, executable: bool) -> Self {
        Self {
            id,
            executable,
            packed: None,
        }
    }
}

impl PartialEq for Blob {
    fn eq(&self, other: &Self) -> bool {
        (self.id, self.executable) == (other.id, other.executable)
    }
}

/// Every file of a version by its path.
pub type Files = BTreeMap<String, Blob>;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    /// Saved by the user.
    Saved,
    /// Saved by the launcher; thinned out with time.
    Auto,
    /// What the folder held before a restore replaced it.
    BeforeRestore,
    /// The result of a restore.
    Restored,
}

impl Kind {
    fn name(self) -> &'static str {
        match self {
            Kind::Saved => "saved",
            Kind::Auto => "auto",
            Kind::BeforeRestore => "before_restore",
            Kind::Restored => "restored",
        }
    }
}

/// What the launcher adds to a version after it was saved.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Extra {
    /// Replaces the comment given when saving.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub comment: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub notes: Vec<Note>,
    /// "Release" and the like; empty text is a mark without a name.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub release: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Note {
    pub id: String,
    /// Unix seconds.
    pub time: i64,
    #[serde(default)]
    pub author: String,
    pub text: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Version {
    pub id: String,
    /// None for an automatic version.
    pub number: Option<u32>,
    pub kind: Kind,
    /// Unix seconds.
    pub time: i64,
    pub author: String,
    pub comment: String,
    pub notes: Vec<Note>,
    pub release: Option<String>,
    /// The version a restore brought back: its number, or its time when it was automatic.
    pub from_number: Option<u32>,
    pub from_time: Option<i64>,
    /// The first files it changed, documents first: a name for a version without a comment.
    pub names: Vec<String>,
    pub added: usize,
    pub modified: usize,
    pub deleted: usize,
    pub renamed: usize,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Same,
    Added,
    Modified,
    Deleted,
    Renamed,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Change {
    pub path: String,
    pub state: State,
    pub old_path: Option<String>,
}

pub struct Store {
    pub repo: Repository,
}

/// Nothing of the user's own git setup may act on a project: no filters, no line-end conversion.
fn isolate() {
    static ONCE: Once = Once::new();
    ONCE.call_once(|| {
        use git2::ConfigLevel::*;
        for level in [System, Global, XDG, ProgramData] {
            // SAFETY: called once, before the first repository is opened (every way in goes through Store).
            let _ = unsafe { git2::opts::set_search_path(level, "") };
        }
        // Volumes without owners (many external disks) are fine: no hook or command is ever run.
        let _ = unsafe { git2::opts::set_verify_owner_validation(false) };
    });
}

impl Store {
    pub fn create(path: &Path) -> CoreResult<Self> {
        isolate();
        let mut options = RepositoryInitOptions::new();
        options
            .bare(true)
            .no_reinit(true)
            .external_template(false)
            .initial_head("main");
        let repo = Repository::init_opts(path, &options).map_err(git)?;
        let mut config = repo.config().map_err(git)?;
        config
            .set_bool("core.fsyncobjectfiles", true)
            .map_err(git)?;
        config.set_bool("core.autocrlf", false).map_err(git)?;
        config
            .set_i64("pack.windowmemory", 512 << 20)
            .map_err(git)?;
        drop(config);
        Ok(Self { repo })
    }

    pub fn open(path: &Path) -> CoreResult<Self> {
        isolate();
        let repo = Repository::open_bare(path).map_err(git)?;
        Ok(Self { repo })
    }

    pub fn head(&self) -> CoreResult<Option<Commit<'_>>> {
        match self.repo.find_reference(BRANCH) {
            Ok(r) => r.peel_to_commit().map(Some).map_err(git),
            Err(e) if e.code() == git2::ErrorCode::NotFound => Ok(None),
            Err(e) => Err(git(e)),
        }
    }

    /// Automatic versions, the newest first.
    pub fn autos(&self) -> CoreResult<Vec<(String, Commit<'_>)>> {
        let mut out = Vec::new();
        for r in self
            .repo
            .references_glob(&format!("{AUTO}*"))
            .map_err(git)?
        {
            let r = r.map_err(git)?;
            let name = r.name().unwrap_or_default().to_string();
            out.push((name, r.peel_to_commit().map_err(git)?));
        }
        // The names are milliseconds, padded to one length.
        out.sort_by(|a, b| b.0.cmp(&a.0));
        Ok(out)
    }

    pub fn drop_auto(&self, name: &str) -> CoreResult<()> {
        self.repo
            .find_reference(name)
            .and_then(|mut r| r.delete())
            .map_err(git)
    }

    /// Numbered versions, the newest first.
    pub fn numbered(&self) -> CoreResult<Vec<Commit<'_>>> {
        let Some(head) = self.head()? else {
            return Ok(vec![]);
        };
        let mut walk = self.repo.revwalk().map_err(git)?;
        walk.set_sorting(Sort::TOPOLOGICAL).map_err(git)?;
        walk.push(head.id()).map_err(git)?;
        walk.map(|id| id.and_then(|id| self.repo.find_commit(id)).map_err(git))
            .collect()
    }

    /// Finds a version of this project; an id of anything else is refused.
    pub fn commit(&self, id: &str) -> CoreResult<Commit<'_>> {
        let missing = || CoreError::new("version_missing", id.to_string());
        let oid = Oid::from_str(id).map_err(|_| missing())?;
        let commit = self.repo.find_commit(oid).map_err(|_| missing())?;
        let known = self.autos()?.iter().any(|(_, c)| c.id() == oid)
            || self.numbered()?.iter().any(|c| c.id() == oid);
        known.then_some(commit).ok_or_else(missing)
    }

    /// All versions, the newest first, with what each changed against the one before it.
    pub fn versions(&self) -> CoreResult<Vec<Version>> {
        let numbered = self.numbered()?;
        let mut all = Vec::new();
        for c in &numbered {
            let before = c.parent(0).ok();
            all.push(self.version(c, before.as_ref())?);
        }
        // An automatic version sits right above the newest numbered one it was made on.
        let place: HashMap<Oid, usize> = numbered
            .iter()
            .enumerate()
            .map(|(i, c)| (c.id(), i))
            .collect();
        let mut groups: Vec<Vec<Version>> = vec![vec![]; numbered.len() + 1];
        let autos = self.autos()?;
        for (i, (_, c)) in autos.iter().enumerate() {
            let base = c.parent(0).ok();
            let older = autos.get(i + 1).map(|(_, c)| c);
            let same_base = |o: &&Commit| o.parent_id(0).ok() == base.as_ref().map(|b| b.id());
            let before = older.filter(same_base).or(base.as_ref());
            let group = match &base {
                Some(b) => place.get(&b.id()).copied().unwrap_or(numbered.len()),
                None => numbered.len(),
            };
            groups[group].push(self.version(c, before)?);
        }
        let mut out = Vec::new();
        let mut all = all.into_iter();
        for group in groups {
            out.extend(group);
            out.extend(all.next());
        }
        Ok(out)
    }

    pub fn version(&self, c: &Commit, before: Option<&Commit>) -> CoreResult<Version> {
        let changes = self.changes(before, c)?;
        let count = |s| changes.iter().filter(|c| c.state == s).count();
        let (comment, trailer) = parse_message(&String::from_utf8_lossy(c.message_bytes()));
        let get = |k: &str| trailer.get(k).cloned();
        let extra = self.extra(c.id())?;
        let mut names: Vec<String> = changes.iter().map(|c| c.path.clone()).collect();
        names.sort_by_key(|n| super::document_kind(n).is_none());
        names.truncate(3);
        Ok(Version {
            id: c.id().to_string(),
            number: get("Number").and_then(|n| n.parse().ok()),
            kind: match get("Kind").as_deref() {
                Some("auto") => Kind::Auto,
                Some("before_restore") => Kind::BeforeRestore,
                Some("restored") => Kind::Restored,
                _ => Kind::Saved,
            },
            time: c.time().seconds(),
            author: c.author().name().unwrap_or_default().trim().to_string(),
            comment: extra.comment.unwrap_or(comment),
            notes: extra.notes,
            release: extra.release,
            from_number: get("From").and_then(|f| f.parse().ok()),
            from_time: get("From").and_then(|f| f.strip_prefix('@')?.parse().ok()),
            names,
            added: count(State::Added),
            modified: count(State::Modified),
            deleted: count(State::Deleted),
            renamed: count(State::Renamed),
        })
    }

    /// How a restore names the version it brings back; read by [`Store::version`].
    pub fn label(&self, c: &Commit) -> String {
        match self.number(c) {
            Some(n) => n.to_string(),
            None => format!("@{}", c.time().seconds()),
        }
    }

    pub fn number(&self, c: &Commit) -> Option<u32> {
        let (_, trailer) = parse_message(&String::from_utf8_lossy(c.message_bytes()));
        trailer.get("Number")?.parse().ok()
    }

    pub fn next_number(&self) -> CoreResult<u32> {
        // The branch may hold commits another git client made: they have no number.
        for c in self.numbered()? {
            if let Some(n) = self.number(&c) {
                return Ok(n + 1);
            }
        }
        Ok(1)
    }

    /// Records `tree` as a version. An automatic one leaves the branch alone.
    pub fn record(
        &self,
        tree: &Tree,
        kind: Kind,
        comment: &str,
        author: &str,
        from: Option<&str>,
    ) -> CoreResult<Commit<'_>> {
        let number = match kind {
            Kind::Auto => None,
            _ => Some(self.next_number()?),
        };
        let message = write_message(comment, number, kind, from);
        // Git needs an e-mail address; a real one would travel with the history.
        let who = Signature::now(&clean_author(author), "launcher@localhost").map_err(git)?;
        let head = self.head()?;
        let parents: Vec<&Commit> = head.iter().collect();
        let target = (kind != Kind::Auto).then_some(BRANCH);
        let id = self
            .repo
            .commit(target, &who, &who, &message, tree, &parents)
            .map_err(git)?;
        if kind == Kind::Auto {
            let mut at = super::now_ms();
            while self
                .repo
                .reference(&format!("{AUTO}{at:015}"), id, false, "auto")
                .is_err()
            {
                at += 1;
                if at > super::now_ms() + 1000 {
                    return Err(CoreError::new("history", "cannot record the version"));
                }
            }
        }
        self.repo.find_commit(id).map_err(git)
    }

    pub fn extra(&self, id: Oid) -> CoreResult<Extra> {
        match self.repo.find_note(Some(NOTES), id) {
            Ok(n) => Ok(serde_json::from_slice(n.message_bytes()).unwrap_or_default()),
            Err(e) if e.code() == git2::ErrorCode::NotFound => Ok(Extra::default()),
            Err(e) => Err(git(e)),
        }
    }

    pub fn set_extra(&self, id: Oid, extra: &Extra) -> CoreResult<()> {
        let who = Signature::now("launcher", "launcher@localhost").map_err(git)?;
        let text = serde_json::to_string(extra)?;
        self.repo
            .note(&who, &who, Some(NOTES), id, &text, true)
            .map(|_| ())
            .map_err(git)
    }

    /// The files of a version. Names are checked: a history may come from another computer.
    pub fn files(&self, commit: &Commit) -> CoreResult<Files> {
        let mut out = Files::new();
        self.collect(&commit.tree().map_err(git)?, "", &mut out, 0)?;
        Ok(out)
    }

    fn collect(&self, tree: &Tree, prefix: &str, out: &mut Files, depth: usize) -> CoreResult<()> {
        for entry in tree.iter() {
            self.entry(&entry, prefix, out, depth)?;
        }
        Ok(())
    }

    fn entry(
        &self,
        entry: &TreeEntry,
        prefix: &str,
        out: &mut Files,
        depth: usize,
    ) -> CoreResult<()> {
        {
            let bad = || CoreError::new("history", format!("a bad file name in {prefix:?}"));
            let name = entry.name().ok_or_else(bad)?;
            if depth > 60 || !safe_name(name) {
                return Err(bad());
            }
            let key = if prefix.is_empty() {
                name.to_string()
            } else {
                format!("{prefix}/{name}")
            };
            match (entry.kind(), entry.filemode()) {
                (Some(ObjectType::Tree), _) => {
                    let sub = self.repo.find_tree(entry.id()).map_err(git)?;
                    if let Some((id, size)) = document::identity(&sub) {
                        let packed = Some((sub.id(), size));
                        let executable = false;
                        out.insert(
                            key,
                            Blob {
                                id,
                                executable,
                                packed,
                            },
                        );
                    } else {
                        self.collect(&sub, &key, out, depth + 1)?;
                    }
                }
                (Some(ObjectType::Blob), mode @ (EXECUTABLE | REGULAR | 0o100664)) => {
                    out.insert(key, Blob::new(entry.id(), mode == EXECUTABLE));
                }
                _ => {} // links and submodules: the launcher never writes them
            }
        }
        Ok(())
    }

    pub fn write_tree(&self, files: &Files) -> CoreResult<Tree<'_>> {
        #[derive(Default)]
        struct Node<'a> {
            files: Vec<(&'a str, Blob)>,
            folders: BTreeMap<&'a str, Node<'a>>,
        }
        fn write(repo: &Repository, node: &Node) -> Result<Oid, git2::Error> {
            let mut b = repo.treebuilder(None)?;
            for (name, blob) in &node.files {
                if let Some((tree, _)) = blob.packed {
                    b.insert(name, tree, FileMode::Tree.into())?;
                    continue;
                }
                let mode = if blob.executable {
                    FileMode::BlobExecutable
                } else {
                    FileMode::Blob
                };
                b.insert(name, blob.id, mode.into())?;
            }
            for (name, sub) in &node.folders {
                b.insert(name, write(repo, sub)?, FileMode::Tree.into())?;
            }
            b.write()
        }
        let mut root = Node::default();
        for (path, blob) in files {
            let mut node = &mut root;
            let mut parts = path.split('/').peekable();
            while let Some(part) = parts.next() {
                if parts.peek().is_some() {
                    node = node.folders.entry(part).or_default();
                } else {
                    node.files.push((part, *blob));
                }
            }
        }
        let id = write(&self.repo, &root).map_err(git)?;
        self.repo.find_tree(id).map_err(git)
    }

    pub fn size(&self, blob: &Blob) -> CoreResult<u64> {
        if let Some((_, size)) = blob.packed {
            return Ok(size);
        }
        let odb = self.repo.odb().map_err(git)?;
        odb.read_header(blob.id).map(|(n, _)| n as u64).map_err(git)
    }

    pub fn has(&self, blob: &Blob) -> bool {
        let id = blob.packed.map_or(blob.id, |(tree, _)| tree);
        self.repo.odb().is_ok_and(|o| o.exists(id))
    }

    /// Stores the content of a file. `split`: as the streams of a document when that saves space.
    pub fn add(&self, path: &Path, executable: bool, split: bool) -> CoreResult<Blob> {
        let fail = |e| CoreError::io(&path.display().to_string(), e);
        let size = std::fs::metadata(path).map_err(fail)?.len();
        if split && size <= document::MAX_DOCUMENT {
            let data = std::fs::read(path).map_err(fail)?;
            let id = Oid::hash_object(ObjectType::Blob, &data).map_err(git)?;
            if let Some(tree) = document::write(&self.repo, &data, id)? {
                let packed = Some((tree, data.len() as u64));
                return Ok(Blob {
                    id,
                    executable,
                    packed,
                });
            }
        }
        let id = self.repo.blob_path(path).map_err(git)?;
        Ok(Blob::new(id, executable))
    }

    /// Writes one file of the history to a new file at `to`.
    pub fn extract(&self, blob: Blob, to: &Path) -> CoreResult<()> {
        use std::os::unix::fs::OpenOptionsExt;
        let fail = |e| CoreError::io(&to.display().to_string(), e);
        // Reading checks the bytes against the id, so a damaged history never reaches the project.
        let write: Box<dyn Fn(&mut std::fs::File) -> std::io::Result<()>> = match blob.packed {
            Some((tree, _)) => {
                let tree = self.repo.find_tree(tree).map_err(git)?;
                let data = document::read(&self.repo, &tree)?;
                Box::new(move |f| f.write_all(&data))
            }
            None => {
                let blob = self.repo.find_blob(blob.id).map_err(git)?;
                Box::new(move |f| f.write_all(blob.content()))
            }
        };
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(if blob.executable { 0o755 } else { 0o644 })
            .open(to)
            .map_err(fail)?;
        write(&mut file).map_err(fail)?;
        file.sync_all().map_err(fail)
    }

    /// What `after` changed. A file with the same content under another name counts as renamed.
    pub fn changes(&self, before: Option<&Commit>, after: &Commit) -> CoreResult<Vec<Change>> {
        let old = before.map(|c| c.tree()).transpose().map_err(git)?;
        let new = after.tree().map_err(git)?;
        let (mut was, mut is) = (Files::new(), Files::new());
        self.differ(old.as_ref(), Some(&new), "", &mut was, &mut is, 0)?;
        Ok(compare(&was, &is))
    }

    /// Collects the files of both folders, passing over what is the same in both.
    fn differ(
        &self,
        old: Option<&Tree>,
        new: Option<&Tree>,
        prefix: &str,
        was: &mut Files,
        is: &mut Files,
        depth: usize,
    ) -> CoreResult<()> {
        let (Some(a), Some(b)) = (old, new) else {
            if let Some(t) = old {
                self.collect(t, prefix, was, depth)?;
            }
            if let Some(t) = new {
                self.collect(t, prefix, is, depth)?;
            }
            return Ok(());
        };
        let folder = |t: &Tree, name: &str| -> CoreResult<bool> {
            let Some(e) = t
                .get_name(name)
                .filter(|e| e.kind() == Some(ObjectType::Tree))
            else {
                return Ok(false);
            };
            let sub = self.repo.find_tree(e.id()).map_err(git)?;
            Ok(document::identity(&sub).is_none())
        };
        let (mut only_a, mut only_b) = (Vec::new(), Vec::new());
        for e in a.iter() {
            let name = e.name().unwrap_or_default();
            match b.get_name(name) {
                Some(o) if o.id() == e.id() && o.filemode() == e.filemode() => {}
                Some(o) if folder(a, name)? && folder(b, name)? => {
                    let (x, y) = (
                        self.repo.find_tree(e.id()).map_err(git)?,
                        self.repo.find_tree(o.id()).map_err(git)?,
                    );
                    let key = format!("{prefix}{}{name}", if prefix.is_empty() { "" } else { "/" });
                    self.differ(Some(&x), Some(&y), &key, was, is, depth + 1)?;
                }
                Some(o) => {
                    only_a.push(e.to_owned());
                    only_b.push(o.to_owned());
                }
                None => only_a.push(e.to_owned()),
            }
        }
        for e in b.iter() {
            if a.get_name(e.name().unwrap_or_default()).is_none() {
                only_b.push(e.to_owned());
            }
        }
        for e in only_a {
            self.entry(&e, prefix, was, depth)?;
        }
        for e in only_b {
            self.entry(&e, prefix, is, depth)?;
        }
        Ok(())
    }
}

/// The differences between two sets of files, by path.
pub fn compare(was: &Files, is: &Files) -> Vec<Change> {
    let mut gone: HashMap<Oid, Vec<&String>> = HashMap::new();
    for (path, blob) in was.iter().rev() {
        if !is.contains_key(path) {
            gone.entry(blob.id).or_default().push(path);
        }
    }
    let mut out = Vec::new();
    for (path, blob) in is {
        let (state, old_path) = match was.get(path) {
            Some(old) if old == blob => continue,
            Some(_) => (State::Modified, None),
            None => match gone.get_mut(&blob.id).and_then(|v| v.pop()) {
                Some(old) => (State::Renamed, Some(old.clone())),
                None => (State::Added, None),
            },
        };
        out.push(Change {
            path: path.clone(),
            state,
            old_path,
        });
    }
    out.extend(gone.into_values().flatten().map(|path| Change {
        path: path.clone(),
        state: State::Deleted,
        old_path: None,
    }));
    out.sort_by(|a, b| a.path.cmp(&b.path));
    out
}

/// A single path component that stays inside its folder.
pub fn safe_name(name: &str) -> bool {
    !name.is_empty()
        && name != "."
        && name != ".."
        && !name.eq_ignore_ascii_case(".git")
        && !name.contains(['/', '\0'])
}

fn clean_author(name: &str) -> String {
    let name: String = name
        .chars()
        .filter(|c| !c.is_control() && !['<', '>'].contains(c))
        .take(100)
        .collect();
    let name = name.trim_matches(|c: char| c.is_whitespace() || ".,:;\"'".contains(c));
    if name.is_empty() { "Mac" } else { name }.to_string()
}

const TRAILER: &str = "\n\nLauncher-";

fn write_message(comment: &str, number: Option<u32>, kind: Kind, from: Option<&str>) -> String {
    let comment = comment.trim();
    // Other git clients show the first line, so it is never empty.
    let mut out = match (comment.is_empty(), number) {
        (false, _) => format!("{comment}{TRAILER}Comment: yes"),
        (true, Some(n)) => format!("Version {n}{TRAILER}Comment: no"),
        (true, None) => format!("Automatic version{TRAILER}Comment: no"),
    };
    if let Some(n) = number {
        out += &format!("\nLauncher-Number: {n}");
    }
    out += &format!("\nLauncher-Kind: {}", kind.name());
    if let Some(from) = from {
        out += &format!("\nLauncher-From: {from}");
    }
    out + "\n"
}

/// The comment and the launcher's own lines, which are always the last paragraph.
fn parse_message(message: &str) -> (String, HashMap<String, String>) {
    let Some(at) = message.rfind(TRAILER) else {
        return (message.trim().to_string(), HashMap::new());
    };
    let trailer: HashMap<String, String> = message[at..]
        .lines()
        .filter_map(|l| l.strip_prefix("Launcher-")?.split_once(": "))
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
    let own = trailer.get("Comment").is_some_and(|c| c == "yes");
    let comment = if own {
        message[..at].to_string()
    } else {
        String::new()
    };
    (comment, trailer)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn messages() {
        let text = write_message(
            " Фланец толще\n\nLauncher-Number: 99 ",
            Some(7),
            Kind::Restored,
            Some("3"),
        );
        let (comment, t) = parse_message(&text);
        assert_eq!(comment, "Фланец толще\n\nLauncher-Number: 99");
        assert_eq!(
            (t["Number"].as_str(), t["Kind"].as_str(), t["From"].as_str()),
            ("7", "restored", "3")
        );
        assert_eq!(
            parse_message(&write_message("", Some(1), Kind::Saved, None)).0,
            ""
        );
        assert_eq!(parse_message("made by git\n").0, "made by git");
        assert_eq!(clean_author(" <> "), "Mac");
    }

    #[test]
    fn names() {
        for bad in ["", ".", "..", ".GIT", "a/b"] {
            assert!(!safe_name(bad), "{bad}");
        }
        assert!(safe_name("Вал 1.SLDPRT"));
    }
}
