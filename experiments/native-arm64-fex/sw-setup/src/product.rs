//! The installed Windows program a configuration names: SOLIDWORKS 2019 to 2027 (product.py of launch.py).
use crate::fail::{other, Result};
use crate::files::clean;
use serde_json::Value;
use std::path::{Component, Path, PathBuf};

pub const EXECUTABLE: &str = "SLDWORKS.exe";
const YEARS: std::ops::RangeInclusive<i64> = 2019..=2027;

#[derive(Debug)]
pub struct Product {
    pub year: i64,
    pub program: PathBuf,
}

impl Product {
    pub fn new(cfg: &Value) -> Result<Self> {
        let year = cfg
            .get("year")
            .map_or(Some(2025), Value::as_i64)
            .filter(|year| YEARS.contains(year));
        let Some(year) = year else {
            return other(format!(
                "This launcher knows SOLIDWORKS {} to {}, not {}",
                YEARS.start(),
                YEARS.end(),
                cfg["year"]
            ));
        };
        let program = match cfg.get("program") {
            None => "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe",
            Some(value) => value.as_str().unwrap_or_default(),
        };
        let program = clean(Path::new(program));
        let named = program
            .file_name()
            .is_some_and(|name| name.to_string_lossy().to_lowercase() == EXECUTABLE.to_lowercase());
        if !named
            || !program.starts_with("drive_c")
            || program
                .components()
                .any(|part| part == Component::ParentDir)
        {
            return other("The program of the configuration must be SLDWORKS.exe on drive C:");
        }
        Ok(Product { year, program })
    }

    /// The registry key SOLIDWORKS keeps its settings in, as .reg files spell it.
    pub fn file_key(&self) -> String {
        format!(
            r"HKEY_CURRENT_USER\Software\SolidWorks\SOLIDWORKS {}",
            self.year
        )
    }
}

/// SOLIDWORKS 2025 is version 33 of the program.
pub fn release_year(major: u16) -> Option<i64> {
    Some(i64::from(major) + 1992).filter(|year| YEARS.contains(year))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_tested_release_is_the_default() {
        let product = Product::new(&json!({})).unwrap();
        assert_eq!(product.year, 2025);
        assert_eq!(
            product.file_key(),
            r"HKEY_CURRENT_USER\Software\SolidWorks\SOLIDWORKS 2025"
        );
        assert_eq!(
            product.program,
            Path::new("drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe")
        );
    }

    #[test]
    fn refuses_what_is_not_solidworks() {
        for cfg in [
            json!({"year": 2018}),
            json!({"year": "2025"}),
            json!({"year": true}),
            json!({"year": null}),
            json!({"program": "drive_c/../../bin/SLDWORKS.exe"}),
            json!({"program": "drive_c/windows/notepad.exe"}),
            json!({"program": "/Applications/SLDWORKS.exe"}),
        ] {
            assert!(Product::new(&cfg).is_err(), "{cfg}");
        }
    }
}
