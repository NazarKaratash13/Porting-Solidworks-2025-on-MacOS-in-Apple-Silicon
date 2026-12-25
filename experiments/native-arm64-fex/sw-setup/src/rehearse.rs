//! A rehearsal of the steps that change the Mac: the same progress messages as `sw-setup programs` and the
//! launcher's own steps, at a readable pace, and nothing written anywhere. The launcher's trial mode
//! uses it so its screens, progress, cancel and error states can be looked at without a second
//! SOLIDWORKS installation; CI uses it to drive the whole wizard path.
use crate::out::{tell, Outcome, Problem};
use serde_json::json;
use std::time::Duration;

/// The stages each step reports, in order. Install and toolbox match `sw-setup programs`; finish is the
/// launcher's own closing work.
pub fn stages(step: &str) -> Option<&'static [&'static str]> {
    match step {
        "wine" => Some(&["download", "verify", "unpack"]),
        "install" => Some(&["components", "prefix", "webView", "installer"]),
        "toolbox" => Some(&["prefix", "toolbox"]),
        "finish" => Some(&["finder", "scan"]),
        _ => None,
    }
}

pub struct Options<'a> {
    pub pace: Duration,
    pub fail_at: Option<&'a str>,
    pub prefix: Option<&'a str>,
}

pub fn run(step: &str, o: Options) -> Outcome {
    let list =
        stages(step).ok_or_else(|| Problem::new("rehearsal", format!("unknown step {step}")))?;
    if let Some(f) = o.fail_at {
        if !list.contains(&f) {
            return Err(Problem::new(
                "rehearsal",
                format!("{step} has no stage {f}"),
            ));
        }
    }
    const PARTS: u64 = 8;
    for stage in list {
        if o.fail_at == Some(*stage) {
            return Err(Problem::new(
                "failed",
                format!("Rehearsal: the {stage} stage failed on purpose."),
            ));
        }
        // Stages that copy report bytes in `sw-setup programs`; show the progress bar the same way.
        let counted = matches!(*stage, "toolbox" | "download");
        if counted {
            for part in 0..=PARTS {
                tell(json!({"stage": stage, "bytes": part, "total": PARTS, "rehearsal": true}));
                std::thread::sleep(o.pace / PARTS as u32);
            }
        } else {
            tell(json!({"stage": stage, "rehearsal": true}));
            std::thread::sleep(o.pace);
        }
    }
    let mut done = json!({"finished": true, "rehearsal": true});
    if step == "install" {
        done["prefix"] = json!(o.prefix.unwrap_or("/rehearsal/SOLIDWORKS 2025"));
    }
    Ok(done)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn quick(fail_at: Option<&str>) -> Options<'_> {
        Options {
            pace: Duration::ZERO,
            fail_at,
            prefix: None,
        }
    }

    #[test]
    fn completes_each_step() {
        for step in ["wine", "install", "toolbox", "finish"] {
            assert_eq!(run(step, quick(None)).unwrap()["finished"], true);
        }
    }

    #[test]
    fn fails_where_asked() {
        assert_eq!(
            run("install", quick(Some("webView"))).unwrap_err().code,
            "failed"
        );
        assert_eq!(
            run("install", quick(Some("nope"))).unwrap_err().code,
            "rehearsal"
        );
        assert_eq!(run("nope", quick(None)).unwrap_err().code, "rehearsal");
    }
}
