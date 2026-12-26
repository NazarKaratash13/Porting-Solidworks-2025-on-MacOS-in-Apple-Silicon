//! # port-core
//!
//! Everything the launcher knows that does not depend on AppKit: the product catalog, typed settings,
//! migration from the 0.7.x launcher, signed update feeds, translations with plural rules, activity
//! statistics, recent documents, installation kits, incidents and report redaction.
//!
//! The Swift app talks to it through one C function (`port_core_call`, see [`ffi`]) that takes a method
//! name and JSON arguments and returns JSON. Methods are listed in [`api::dispatch`]. The same methods are
//! available from the command line: `port-cli call <method> '<json>'`.

pub mod activity;
pub mod api;
pub mod autorecover;
pub mod catalog;
pub mod dates;
pub mod drawings;
pub mod error;
pub mod ffi;
pub mod fsx;
pub mod i18n;
pub mod incidents;
pub mod kit;
pub mod launchlog;
pub mod legacy;
pub mod projects;
pub mod recents;
pub mod redact;
pub mod settings;
pub mod state;
pub mod updates;
pub mod version;

pub mod embedded {
    include!(concat!(env!("OUT_DIR"), "/embedded.rs"));
}

pub use error::{CoreError, CoreResult};

/// Keeps the C interface of the drawings (`sw_drawing.h`) in the static library the app links.
pub use sw_drawing::ffi::{sw_drawing_add_fonts, sw_drawing_free, sw_drawing_pdf};

/// Version of this library; the app shows it next to its own.
pub const CORE_VERSION: &str = env!("CARGO_PKG_VERSION");
