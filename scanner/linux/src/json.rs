//! Writes the result as one line of ASCII JSON.
use crate::walk::Scan;
use std::io::{self, Write};
use std::os::unix::ffi::OsStrExt;

/// JSON string for a file name. File names are bytes, not text: a byte that is not valid UTF-8
/// becomes U+DC80..U+DCFF, which Python's json reads back as exactly the same name (os.fsdecode).
fn string(out: &mut impl Write, bytes: &[u8]) -> io::Result<()> {
    out.write_all(b"\"")?;
    for chunk in bytes.utf8_chunks() {
        for c in chunk.valid().chars() {
            match c {
                '"' => out.write_all(b"\\\"")?,
                '\\' => out.write_all(b"\\\\")?,
                ' '..='~' => out.write_all(&[c as u8])?,
                _ => {
                    for u in c.encode_utf16(&mut [0; 2]) {
                        write!(out, "\\u{u:04x}")?;
                    }
                }
            }
        }
        for b in chunk.invalid() {
            write!(out, "\\udc{b:02x}")?;
        }
    }
    out.write_all(b"\"")
}

fn list<T>(
    out: &mut impl Write,
    key: &str,
    items: impl IntoIterator<Item = T>,
    mut item: impl FnMut(&mut dyn Write, T) -> io::Result<()>,
) -> io::Result<()> {
    write!(out, ",\"{key}\":[")?;
    for (i, x) in items.into_iter().enumerate() {
        if i > 0 {
            out.write_all(b",")?;
        }
        item(out, x)?;
    }
    out.write_all(b"]")
}

pub fn write(out: &mut impl Write, s: &Scan) -> io::Result<()> {
    write!(out, "{{\"files\":{},\"bytes\":{}", s.files, s.bytes)?;
    // [parent (-1 for the root), own bytes, denied, name]
    list(out, "dirs", &s.dirs, |mut o, d| {
        let parent = d.parent.map_or(-1, |p| p as i64);
        write!(o, "[{parent},{},{},", d.own, d.denied as u8)?;
        string(&mut o, d.name.as_bytes())?;
        o.write_all(b"]")
    })?;
    list(out, "skipped", &s.skipped, |mut o, (dir, name)| {
        write!(o, "[{dir},")?;
        string(&mut o, name.as_bytes())?;
        o.write_all(b"]")
    })?;
    list(out, "big", &s.big, |mut o, b| {
        let ((ms, mn), (cs, cn)) = (b.mtime, b.ctime);
        write!(o, "[{},{},{ms},{mn},{cs},{cn},", b.dir, b.size)?;
        string(&mut o, b.name.as_bytes())?;
        o.write_all(b"]")
    })?;
    list(out, "top", &s.top, |mut o, (size, dir, name)| {
        write!(o, "[{dir},{size},")?;
        string(&mut o, name.as_bytes())?;
        o.write_all(b"]")
    })?;
    list(out, "exts", &s.exts, |mut o, (ext, size)| {
        write!(o, "[{size},")?;
        string(&mut o, ext)?;
        o.write_all(b"]")
    })?;
    out.write_all(b"}\n")
}

#[cfg(test)]
mod tests {
    #[test]
    fn strings_are_escaped() {
        let mut v = Vec::new();
        super::string(&mut v, b"a\"\\\n\x1b\xc3\xb1\xf0\x9f\xa6\x9d\xff").unwrap();
        let want = "\"a\\\"\\\\\\u000a\\u001b\\u00f1\\ud83e\\udd9d\\udcff\"";
        assert_eq!(String::from_utf8(v).unwrap(), want);
    }
}
