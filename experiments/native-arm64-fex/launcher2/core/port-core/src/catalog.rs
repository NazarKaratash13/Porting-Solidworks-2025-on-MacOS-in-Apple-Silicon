//! The product catalog (`catalog/products.json`, embedded at build time).

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::sync::OnceLock;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Catalog {
    pub format: u32,
    pub products: Vec<Product>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Product {
    pub id: String,
    pub name: String,
    pub vendor: String,
    pub glyph: String,
    pub accent: String,
    #[serde(default)]
    pub beta: bool,
    /// The set of Wine/graphics fixes the product runs with: "solidworks", "ansys" or "generic"
    /// (docs/PROFILES.md). Products the catalog does not list use "generic".
    #[serde(default)]
    pub profile: String,
    pub documents: Vec<DocumentType>,
    pub filters: Vec<String>,
    pub kit: KitRules,
    #[serde(default)]
    pub years: Vec<u32>,
    #[serde(default)]
    pub settings: Vec<SettingSpec>,
    #[serde(default)]
    pub integrations: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DocumentType {
    pub ext: String,
    pub kind: String,
    pub uti: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct KitRules {
    pub setup: Vec<String>,
    #[serde(default)]
    pub markers: Vec<String>,
    #[serde(default)]
    pub name_hints: Vec<String>,
    pub required_gb: u64,
}

/// One setting of a program. The settings page renders these; the engine adapter turns them into
/// command-line arguments (`arg`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SettingSpec {
    pub id: String,
    pub kind: String,
    #[serde(default)]
    pub options: Vec<String>,
    #[serde(default)]
    pub source: Option<String>,
    pub default: Value,
    #[serde(default)]
    pub arg: Option<String>,
    #[serde(default)]
    pub disabled_when: BTreeMap<String, Value>,
}

pub fn catalog() -> &'static Catalog {
    static CATALOG: OnceLock<Catalog> = OnceLock::new();
    CATALOG.get_or_init(|| {
        serde_json::from_str(crate::embedded::PRODUCTS_JSON).expect("catalog/products.json is valid")
    })
}

pub fn product(id: &str) -> Option<&'static Product> {
    catalog().products.iter().find(|p| p.id == id)
}

/// (product, document type) of a file extension, case-insensitive.
pub fn document_type(ext: &str) -> Option<(&'static Product, &'static DocumentType)> {
    let ext = ext.to_ascii_lowercase();
    catalog()
        .products
        .iter()
        .find_map(|p| p.documents.iter().find(|d| d.ext == ext).map(|d| (p, d)))
}

/// Every extension the launcher opens, for Info.plist and the open panel.
pub fn all_extensions() -> Vec<String> {
    catalog().products.iter().flat_map(|p| p.documents.iter().map(|d| d.ext.clone())).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn catalog_is_consistent() {
        let c = catalog();
        assert!(c.products.iter().any(|p| p.id == "solidworks"));
        let mut seen = std::collections::HashSet::new();
        for p in &c.products {
            assert!(seen.insert(p.id.clone()), "duplicate product {}", p.id);
            for f in &p.filters {
                assert!(p.documents.iter().any(|d| &d.kind == f), "{}: filter {f} has no documents", p.id);
            }
            assert!(matches!(p.profile.as_str(), "solidworks" | "ansys" | "generic"), "{}: profile {:?}", p.id, p.profile);
            for s in &p.settings {
                assert!(matches!(s.kind.as_str(), "choice" | "toggle"), "{}: setting {}", p.id, s.id);
            }
        }
        assert_eq!(document_type("SLDASM").unwrap().1.kind, "assembly");
    }
}
