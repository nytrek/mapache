//! mapache-scan: walks a folder tree in parallel and reports the space each folder uses on disk.
//!
//! Usage: mapache-scan [--skip PATH]... [--skip-name NAME]... [--big-min N] [--top N] -- ROOT
//!
//! Read-only: it only lists folders and reads metadata, and never follows symlinks.
//! stdout: progress lines `P <files> <bytes>`, then one line with the JSON result.
#![forbid(unsafe_code)]

mod json;
mod walk;

use std::ffi::OsString;
use std::io::{self, BufWriter, Write};
use std::path::PathBuf;
use std::process::ExitCode;

fn parse(args: impl Iterator<Item = OsString>) -> Result<walk::Options, String> {
    let mut o = walk::Options::default();
    let mut args = args;
    let mut root = None;
    while let Some(a) = args.next() {
        let mut value = || {
            args.next()
                .ok_or(format!("missing value for {}", a.to_string_lossy()))
        };
        let number = |v: OsString| {
            v.to_str()
                .and_then(|s| s.parse::<u64>().ok())
                .ok_or("not a number".to_string())
        };
        match a.to_str() {
            Some("--skip") => {
                o.skip_paths.insert(PathBuf::from(value()?));
            }
            Some("--skip-name") => {
                o.skip_names.insert(value()?);
            }
            Some("--big-min") => o.big_min = number(value()?)?,
            Some("--top") => o.top = number(value()?)? as usize,
            Some("--") => root = Some(PathBuf::from(value()?)),
            _ => return Err(format!("unknown argument: {}", a.to_string_lossy())),
        }
    }
    o.root = root.ok_or("missing ROOT")?;
    if !o.root.is_absolute() {
        return Err("ROOT must be absolute".into());
    }
    Ok(o)
}

fn main() -> ExitCode {
    let opts = match parse(std::env::args_os().skip(1)) {
        Ok(o) => o,
        Err(e) => {
            eprintln!("mapache-scan: {e}");
            return ExitCode::from(64);
        }
    };
    let result = walk::scan(&opts, |files, bytes| {
        let mut out = io::stdout().lock();
        // A failed write means the reader is gone: stop working for nobody.
        writeln!(out, "P {files} {bytes}")
            .and_then(|_| out.flush())
            .is_ok()
    });
    let Some(result) = result else {
        return ExitCode::from(1);
    };
    let mut out = BufWriter::new(io::stdout().lock());
    match json::write(&mut out, &result).and_then(|_| out.flush()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::from(1),
    }
}
