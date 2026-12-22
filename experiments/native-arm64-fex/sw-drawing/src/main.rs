//! `sw-drawing [--fonts DIR]... [--sheets N] in.slddrw out.pdf`

use std::path::{Path, PathBuf};
use std::process::ExitCode;

const USAGE: &str = "usage: sw-drawing [--fonts DIR]... [--sheets N] drawing.slddrw out.pdf";

fn main() -> ExitCode {
    let mut files: Vec<PathBuf> = Vec::new();
    let mut sheets = 0;
    let mut args = std::env::args_os().skip(1);
    while let Some(arg) = args.next() {
        match arg.to_str() {
            Some("--fonts") => match args.next() {
                Some(dir) => sw_drawing::fonts::add_folder(Path::new(&dir)),
                None => return usage(),
            },
            Some("--sheets") => match args.next().and_then(|n| n.to_str()?.parse().ok()) {
                Some(n) => sheets = n,
                None => return usage(),
            },
            Some(option) if option.starts_with("--") => return usage(),
            _ => files.push(arg.into()),
        }
    }
    let [input, output] = files.as_slice() else {
        return usage();
    };
    match sw_drawing::to_pdf(input, sheets) {
        Ok((pdf, skipped)) => {
            if let Err(e) = std::fs::write(output, pdf) {
                eprintln!("cannot write {}: {e}", output.display());
                return ExitCode::from(2);
            }
            if skipped > 0 {
                eprintln!("{skipped} things could not be drawn");
            }
            ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("{}: {e}", input.display());
            ExitCode::FAILURE
        }
    }
}

fn usage() -> ExitCode {
    eprintln!("{USAGE}");
    ExitCode::from(2)
}
