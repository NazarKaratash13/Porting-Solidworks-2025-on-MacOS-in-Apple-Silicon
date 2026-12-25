//! Every method the app can call. To add one: write the function in its module, add a line to
//! [`dispatch`], add a Swift wrapper in `PortKit/CoreAPI.swift`. Arguments and results are JSON.

use crate::state::{self, Roots};
use crate::{activity, autorecover, catalog, drawings, fsx, i18n, incidents, kit, launchlog, legacy, projects, recents, redact, settings, updates};
use crate::{CoreError, CoreResult, CORE_VERSION};
use serde::de::DeserializeOwned;
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

fn arg<T: DeserializeOwned>(args: &Value, key: &str) -> CoreResult<T> {
    serde_json::from_value(args.get(key).cloned().unwrap_or(Value::Null))
        .map_err(|e| CoreError::bad_args(format!("{key}: {e}")))
}

fn opt<T: DeserializeOwned>(args: &Value, key: &str) -> Option<T> {
    args.get(key).cloned().and_then(|v| serde_json::from_value(v).ok())
}

fn whole<T: DeserializeOwned>(args: &Value) -> CoreResult<T> {
    serde_json::from_value(args.clone()).map_err(|e| CoreError::bad_args(e.to_string()))
}

fn to<T: serde::Serialize>(v: T) -> CoreResult<Value> {
    Ok(serde_json::to_value(v)?)
}

pub fn dispatch(method: &str, args: &Value) -> CoreResult<Value> {
    match method {
        "core.info" => to(json!({
            "version": CORE_VERSION,
            "languages": i18n::languages().len(),
            "products": catalog::catalog().products.iter().map(|p| p.id.clone()).collect::<Vec<_>>(),
        })),
        "core.configure" => {
            let roots: Roots = serde_json::from_value(args.clone()).map_err(|e| CoreError::bad_args(e.to_string()))?;
            state::configure(roots)?;
            to(true)
        }

        "catalog.products" => to(catalog::catalog()),

        "i18n.languages" => to(i18n::languages()),
        "i18n.match" => to(i18n::best_match(&arg::<Vec<String>>(args, "preferred")?)),
        "i18n.table" => to(i18n::table(&arg::<String>(args, "lang")?)),
        "i18n.format" => {
            let lang: String = arg(args, "lang")?;
            let key: String = arg(args, "key")?;
            let a: Map<String, Value> = opt(args, "args").unwrap_or_default();
            to(i18n::format(&lang, &key, &a))
        }
        "i18n.check" => to(i18n::check()),
        "i18n.keys" => to(i18n::keys()),

        "settings.load" => to(settings::load(&state::roots()?)?),
        "settings.save" => {
            let s: settings::Settings = arg(args, "settings")?;
            settings::save(&state::roots()?, &s)?;
            to(s)
        }
        "settings.update" => {
            let roots = state::roots()?;
            let current = settings::load(&roots)?;
            let s = settings::merge(&current, arg::<Value>(args, "patch")?)?;
            settings::save(&roots, &s)?;
            to(s)
        }
        "settings.set_program" => {
            let roots = state::roots()?;
            let mut s = settings::load(&roots)?;
            settings::set_program_value(&mut s, &arg::<String>(args, "program")?, &arg::<String>(args, "product")?, &arg::<String>(args, "key")?, arg(args, "value")?)?;
            settings::save(&roots, &s)?;
            to(s)
        }
        "settings.engine_args" => {
            let s = settings::load(&state::roots()?)?;
            to(settings::engine_args(&s, &arg::<String>(args, "program")?, &arg::<String>(args, "product")?))
        }

        "programs.list" => {
            let roots = state::roots()?;
            to(legacy::programs(&roots, &settings::load(&roots)?))
        }
        "programs.languages" => {
            let roots = state::roots()?;
            let list = legacy::programs(&roots, &settings::load(&roots)?);
            to(legacy::installed_languages(legacy::require(&list, &arg::<String>(args, "program")?)?))
        }
        "programs.add_custom" => to(legacy::add_custom(
            &state::roots()?,
            &opt::<String>(args, "name").unwrap_or_default(),
            &arg::<String>(args, "executable")?,
            &arg::<String>(args, "prefix")?,
        )?),
        "programs.remove_custom" => {
            legacy::remove_custom(&state::roots()?, &arg::<String>(args, "program")?)?;
            to(true)
        }
        "programs.moved" => {
            let (roots, old, new) = (state::roots()?, arg::<String>(args, "from")?, arg::<String>(args, "to")?);
            legacy::moved(&roots, &old, &new)?;
            recents::moved(&roots, &old, &new)?;
            to(true)
        }
        "programs.record_launch" => {
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
            legacy::record_launch(&state::roots()?, &arg::<String>(args, "program")?, arg(args, "ok")?, opt(args, "code"), now)?;
            to(true)
        }

        "migration.plan" => {
            let roots = state::roots()?;
            let defaults: Map<String, Value> = opt(args, "defaults").unwrap_or_default();
            to(legacy::plan(&roots, &defaults, &settings::load(&roots)?))
        }
        "migration.apply" => {
            let roots = state::roots()?;
            let defaults: Map<String, Value> = opt(args, "defaults").unwrap_or_default();
            let mut plan = legacy::plan(&roots, &defaults, &settings::load(&roots)?);
            plan.settings.launcher.migrated_from = Some(opt::<String>(args, "from").unwrap_or_else(|| "0.7".into()));
            settings::save(&roots, &plan.settings)?;
            to(plan)
        }

        "recents.list" => {
            let roots = state::roots()?;
            let list = legacy::programs(&roots, &settings::load(&roots)?);
            let drives = session_drives(&roots, &list);
            let limit = opt::<usize>(args, "limit").unwrap_or(recents::LIMIT);
            to(recents::list(&roots, &list.programs, &drives, limit))
        }
        "recents.record" => {
            recents::record(&state::roots()?, &arg::<Vec<String>>(args, "paths")?)?;
            to(true)
        }
        "recents.hide" => {
            recents::hide(&state::roots()?, &arg::<String>(args, "path")?)?;
            to(true)
        }

        "autorecover.scan" | "autorecover.documents" => {
            let roots = state::roots()?;
            let list = legacy::programs(&roots, &settings::load(&roots)?);
            let drives = session_drives(&roots, &list);
            let recent: Vec<String> =
                recents::list(&roots, &list.programs, &drives, 4 * recents::LIMIT).into_iter().map(|e| e.path).collect();
            if method == "autorecover.documents" {
                to(autorecover::documents(&roots, &list.programs, &drives, &recent))
            } else {
                to(autorecover::scan(&roots, &list.programs, &drives, &recent))
            }
        }
        "autorecover.restore" => {
            let req: autorecover::RestoreRequest = serde_json::from_value(args.clone()).map_err(|e| CoreError::bad_args(e.to_string()))?;
            // Never into the folders scan reads, or the restored file would be offered as another copy.
            let mut forbidden = Vec::new();
            if let Ok(roots) = state::roots() {
                let list = legacy::programs(&roots, &settings::load(&roots).unwrap_or_default());
                let drives = session_drives(&roots, &list);
                for p in list.programs.iter().filter(|p| p.product == "solidworks") {
                    forbidden.extend(autorecover::program_folders(p, &drives));
                }
                forbidden.push(autorecover::vault_dir(&roots));
            }
            let path = autorecover::restore(&req, &forbidden)?;
            // The copy exists either way: being listed in recents is a convenience.
            if let Ok(roots) = state::roots() {
                let _ = recents::record(&roots, std::slice::from_ref(&path));
            }
            to(path)
        }
        "autorecover.running" => {
            let roots = state::roots()?;
            to(autorecover::any_running(&legacy::programs(&roots, &settings::load(&roots)?).programs))
        }
        "autorecover.dismiss" => {
            autorecover::dismiss(&state::roots()?, &arg::<Vec<String>>(args, "ids")?)?;
            to(true)
        }
        "autorecover.snapshot" => {
            let roots = state::roots()?;
            let list = legacy::programs(&roots, &settings::load(&roots)?);
            let policy: autorecover::VaultPolicy = if args.is_null() {
                autorecover::VaultPolicy::default()
            } else {
                serde_json::from_value(args.clone()).map_err(|e| CoreError::bad_args(e.to_string()))?
            };
            let drives = session_drives(&roots, &list);
            let recent = || recents::list(&roots, &list.programs, &drives, 4 * recents::LIMIT).into_iter().map(|e| e.path).collect();
            to(autorecover::snapshot(&roots, &list.programs, &drives, &policy, recent)?)
        }
        "autorecover.status" => {
            let roots = state::roots()?;
            let list = legacy::programs(&roots, &settings::load(&roots)?);
            to(autorecover::status(&list.programs, &session_drives(&roots, &list)))
        }

        "projects.list" => to(projects::list(&state::roots()?)?),
        "projects.inspect" => to(projects::inspect(&state::roots()?, &arg::<String>(args, "path")?)?),
        "projects.outside_parts" => to(projects::outside_parts(&state::roots()?, &arg::<String>(args, "path")?)?),
        "projects.create" => to(projects::create(&state::roots()?, &whole(args)?)?),
        "projects.update" => to(projects::update(&state::roots()?, &arg::<String>(args, "project")?, &whole(args)?)?),
        "projects.remove" => {
            projects::remove(&state::roots()?, &arg::<String>(args, "project")?, arg(args, "forget")?)?;
            to(true)
        }
        "projects.status" => to(projects::status(&state::roots()?, &arg::<String>(args, "project")?)?),
        "projects.save" => to(projects::save(
            &state::roots()?,
            &arg::<String>(args, "project")?,
            &opt::<String>(args, "comment").unwrap_or_default(),
            &opt::<String>(args, "author").unwrap_or_default(),
        )?),
        "projects.autosave" => to(projects::autosave(
            &state::roots()?,
            &arg::<String>(args, "project")?,
            &opt::<String>(args, "author").unwrap_or_default(),
        )?),
        "projects.versions" => {
            to(projects::versions(&state::roots()?, &arg::<String>(args, "project")?, opt::<String>(args, "path").as_deref())?)
        }
        "projects.version_files" => to(projects::version_files(
            &state::roots()?,
            &arg::<String>(args, "project")?,
            &arg::<String>(args, "version")?,
            opt::<String>(args, "against").as_deref(),
        )?),
        "projects.annotate" => {
            to(projects::annotate(&state::roots()?, &arg::<String>(args, "project")?, &arg::<String>(args, "version")?, &whole(args)?)?)
        }
        "projects.restore" => to(projects::restore::run(&state::roots()?, &arg::<String>(args, "project")?, &whole(args)?)?),
        "projects.file" => to(projects::file(
            &state::roots()?,
            &arg::<String>(args, "project")?,
            &arg::<String>(args, "version")?,
            &arg::<String>(args, "path")?,
        )?),
        "projects.export" => {
            projects::export(
                &state::roots()?,
                &arg::<String>(args, "project")?,
                &arg::<String>(args, "version")?,
                &arg::<String>(args, "to")?,
            )?;
            to(true)
        }
        "projects.progress" => to(projects::progress(&arg::<String>(args, "path")?)),
        "projects.solidworks_running" => to(projects::scan::solidworks_running()),
        "projects.history_size" => to(projects::history_size(&state::roots()?, &arg::<String>(args, "project")?)?),
        "projects.compact" => to(projects::compact::run(&state::roots()?, &arg::<String>(args, "project")?, false)?),
        "projects.free_space" => to(projects::free_space(&state::roots()?, &arg::<String>(args, "project")?)?),

        "activity.grid" => {
            let mut req: activity::GridRequest = serde_json::from_value(args.clone()).map_err(|e| CoreError::bad_args(e.to_string()))?;
            if req.path.is_none() && req.days.is_none() {
                let roots = state::roots()?;
                let product = opt::<String>(args, "product").unwrap_or_else(|| "solidworks".into());
                req.path = Some(usage_file(&roots, &product).to_string_lossy().to_string());
            }
            to(activity::grid(&req)?)
        }

        "updates.check" => {
            let req: updates::CheckRequest = serde_json::from_value(args.clone()).map_err(|e| CoreError::bad_args(e.to_string()))?;
            to(updates::check(&req)?)
        }
        "updates.verify_file" => {
            updates::verify_file(&arg::<String>(args, "path")?, &arg::<String>(args, "sha256")?, arg(args, "size")?)?;
            to(true)
        }
        "updates.previous" => to(legacy::previous_versions(&state::roots()?)),

        "drawing.save_pdf" => to(drawings::save_pdf(
            Path::new(&arg::<String>(args, "input")?),
            opt::<String>(args, "output").as_deref().map(Path::new),
            &opt::<Vec<PathBuf>>(args, "fonts").unwrap_or_default(),
        )?),

        "kit.inspect" => to(kit::inspect(&arg::<String>(args, "path")?)?),
        "fs.disk_usage" => to(fsx::disk_usage(Path::new(&arg::<String>(args, "path")?))),
        "report.redact" => to(redact::redact(&arg::<String>(args, "text")?, &opt::<Vec<String>>(args, "names").unwrap_or_default())),
        "incidents.list" => to(incidents::list(&state::roots()?)),
        "incidents.mark" => {
            incidents::mark(&state::roots()?, &arg::<String>(args, "id")?, &arg::<String>(args, "state")?)?;
            to(true)
        }
        "incidents.preview" => {
            to(incidents::preview(&state::roots()?, &arg::<String>(args, "id")?, &opt::<Vec<String>>(args, "names").unwrap_or_default())?)
        }
        "incidents.report" => to(incidents::report(
            &state::roots()?,
            &incidents::Request {
                dsn: &arg::<String>(args, "dsn")?,
                id: opt::<String>(args, "id").as_deref(),
                comment: &opt::<String>(args, "comment").unwrap_or_default(),
                names: &opt::<Vec<String>>(args, "names").unwrap_or_default(),
                picture: opt::<String>(args, "picture").as_deref().map(Path::new),
                language: &opt::<String>(args, "language").unwrap_or_default(),
                version: &opt::<String>(args, "version").unwrap_or_default(),
            },
        )?),
        "launchlog.summarize" => {
            let text = match opt::<String>(args, "path") {
                Some(p) => std::fs::read_to_string(p).map_err(|e| CoreError::io("log", e))?,
                None => arg::<String>(args, "text")?,
            };
            to(launchlog::summarize(&text))
        }
        _ => Err(CoreError::new("unknown_method", method.to_string())),
    }
}

/// Windows drive letters of a session and their Mac folders (C: is inside each prefix).
fn session_drives(roots: &Roots, list: &legacy::ProgramList) -> BTreeMap<String, PathBuf> {
    let mut drives: BTreeMap<String, PathBuf> = BTreeMap::new();
    if let Some(home) = &roots.home {
        drives.insert(list.home_drive.to_ascii_uppercase(), home.clone());
    }
    if let Some(w) = &list.workspace {
        drives.insert("W".into(), PathBuf::from(w));
    }
    drives.insert("Z".into(), PathBuf::from("/"));
    drives
}

/// usage.json of a product: SOLIDWORKS keeps the 0.7.x file the engine writes, others their own.
pub fn usage_file(roots: &Roots, product: &str) -> PathBuf {
    if product == "solidworks" {
        if let Some(l) = &roots.legacy {
            return l.join("usage.json");
        }
        return roots.data.join("usage.json");
    }
    roots.data.join(format!("usage-{product}.json"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unknown_method() {
        assert_eq!(dispatch("nope", &Value::Null).unwrap_err().code, "unknown_method");
        assert!(dispatch("core.info", &Value::Null).is_ok());
        assert_eq!(dispatch("i18n.match", &json!({"preferred": ["ru-RU"]})).unwrap(), json!("ru"));
        assert_eq!(dispatch("autorecover.restore", &json!({})).unwrap_err().code, "bad_arguments");
    }
}
