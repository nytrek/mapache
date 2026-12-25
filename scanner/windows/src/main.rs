//! mapache-scan: reads the NTFS Master File Table of a volume and reports folder sizes.
//!
//! Output (stdout) is the JSON consumed by mapache/core/scan.py, or a short text summary with
//! `--summary`. Requires administrator rights. Exit code 2 = cannot open the volume.

mod ntfs;
mod win;

use ntfs::{Name, Record, EXTEND_RECORD, FIRST_USER_RECORD, ROOT_RECORD};
use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};
use std::io::{self, BufWriter, Write};
use std::time::Instant;

// Offline and recall-on-data-access mark cloud placeholders. 0x40000 is NOT used here: in the raw
// $STANDARD_INFORMATION it means "has extended attributes" (e.g. Code Integrity hints on system binaries).
const CLOUD_ATTRS: u32 = 0x1000 | 0x400000;

fn is_cloud(attrs: u32) -> bool {
    attrs & CLOUD_ATTRS != 0
}
const SKIP_TAGS: [u32; 2] = [0xA000_0003, 0xA000_000C]; // junctions and symlinks
const CHUNK: usize = 16 << 20;

struct Opts {
    drive: char,
    summary: bool,
    big_min: u64,
    top_n: usize,
}

fn parse_args() -> Result<Opts, String> {
    let mut o = Opts {
        drive: 'C',
        summary: false,
        big_min: 200 << 20,
        top_n: 60,
    };
    let mut args = std::env::args().skip(1);
    while let Some(a) = args.next() {
        match a.as_str() {
            "--summary" => o.summary = true,
            "--big-min" => {
                o.big_min = args
                    .next()
                    .and_then(|v| v.parse().ok())
                    .ok_or("--big-min needs bytes")?
            }
            "--top" => {
                o.top_n = args
                    .next()
                    .and_then(|v| v.parse().ok())
                    .ok_or("--top needs a number")?
            }
            d if d.len() <= 2 && d.chars().next().is_some_and(|c| c.is_ascii_alphabetic()) => {
                o.drive = d.chars().next().unwrap().to_ascii_uppercase()
            }
            _ => return Err(format!("unknown argument: {a}")),
        }
    }
    Ok(o)
}

/// Read every MFT record and merge extension records into their base record.
fn read_mft(vol: &win::Volume) -> Result<Vec<Option<Record>>, String> {
    let mut boot = vec![0u8; 512];
    vol.read_at(0, &mut boot)
        .map_err(|e| format!("boot sector: {e}"))?;
    let b = ntfs::parse_boot(&boot)?;
    let rs = b.record_size as usize;

    // Record 0 is $MFT itself; its $DATA runs say where the rest of the table lives.
    let mut first = vec![0u8; rs.max(b.bytes_per_sector as usize)];
    vol.read_at(b.mft_cluster * b.cluster_size, &mut first)
        .map_err(|e| format!("$MFT: {e}"))?;
    first.truncate(rs);
    if !ntfs::apply_fixups(&mut first) {
        return Err("corrupt $MFT record".into());
    }
    let runs = ntfs::data_runs(&first).ok_or("no $DATA in $MFT")?;
    let total: u64 = runs.iter().map(|r| r.1 * b.cluster_size).sum::<u64>() / b.record_size;

    let mut table: Vec<Option<Record>> = Vec::with_capacity(total as usize);
    table.resize_with(total as usize, || None);
    let mut buf = vec![0u8; CHUNK];
    let mut id = 0u64;
    for (lcn, len) in runs {
        let (mut off, end) = (lcn * b.cluster_size, (lcn + len) * b.cluster_size);
        while off < end {
            let n = ((end - off) as usize).min(CHUNK);
            vol.read_at(off, &mut buf[..n])
                .map_err(|e| format!("reading MFT: {e}"))?;
            for rec in buf[..n].chunks_exact_mut(rs) {
                if ntfs::apply_fixups(rec) {
                    if let Some(r) = ntfs::parse_record(rec) {
                        merge(&mut table, id, r);
                    }
                }
                id += 1;
            }
            off += n as u64;
        }
    }
    Ok(table)
}

fn merge(table: &mut [Option<Record>], id: u64, r: Record) {
    if r.base == 0 {
        let slot = &mut table[id as usize];
        match slot {
            Some(existing) => {
                // Extension records seen first left a placeholder; keep their names and size.
                let mut r = r;
                r.names.append(&mut existing.names);
                r.size = r.size.or(existing.size);
                *slot = Some(r);
            }
            None => *slot = Some(r),
        }
        return;
    }
    let Some(slot) = table.get_mut(r.base as usize) else {
        return;
    };
    let base = slot.get_or_insert_with(|| Record {
        in_use: false,
        ..Default::default()
    });
    base.names.extend(r.names);
    if base.size.is_none() {
        base.size = r.size;
    }
}

fn unix_time(ft: u64) -> f64 {
    if ft == 0 {
        0.0
    } else {
        ft as f64 / 1e7 - 11_644_473_600.0
    }
}

struct Scan {
    root: String,
    dirs: Vec<(String, u64)>, // path, bytes of direct files
    dir_parent: Vec<usize>,   // index into dirs, usize::MAX for the root
    files: u64,
    bytes: u64,
    cloud: u64,
    big: Vec<(String, u64, f64, f64)>,
    top: Vec<(u64, String)>,
    exts: HashMap<String, u64>,
    records: usize,
}

fn build(table: &[Option<Record>], drive: char, big_min: u64, top_n: usize) -> Scan {
    let n = table.len();
    let root = format!("{drive}:\\");
    let usable = |id: usize| -> Option<&Record> {
        let r = table.get(id)?.as_ref()?;
        let system = (id as u64) < FIRST_USER_RECORD && id as u64 != ROOT_RECORD;
        (r.in_use && !system && !SKIP_TAGS.contains(&r.reparse_tag)).then_some(r)
    };

    // Resolve directory paths iteratively (no recursion: deep trees would overflow the stack).
    const UNKNOWN: usize = usize::MAX - 1;
    const DEAD: usize = usize::MAX;
    let mut slot = vec![UNKNOWN; n]; // record id -> index in `dirs`, or DEAD
    let mut dirs: Vec<(String, u64)> = vec![(root.clone(), 0)];
    let mut dir_parent = vec![usize::MAX];
    slot[ROOT_RECORD as usize] = 0;
    for id in 0..n {
        if slot[id] != UNKNOWN {
            continue;
        }
        let mut chain = Vec::new();
        let mut cur = id;
        let resolved = loop {
            if slot[cur] != UNKNOWN {
                break slot[cur];
            }
            let ok = usable(cur)
                .filter(|r| r.is_dir)
                .and_then(|r| r.names.first());
            match ok {
                Some(Name { parent, .. })
                    if *parent != EXTEND_RECORD
                        && (*parent as usize) < n
                        && !chain.contains(&cur)
                        && chain.len() < 4096 =>
                {
                    chain.push(cur);
                    cur = *parent as usize;
                }
                _ => break DEAD,
            }
        };
        let mut parent_idx = resolved;
        for &d in chain.iter().rev() {
            if parent_idx == DEAD {
                slot[d] = DEAD;
                continue;
            }
            let name = &table[d].as_ref().unwrap().names[0].name;
            let base = &dirs[parent_idx].0;
            let path = if base.ends_with('\\') {
                format!("{base}{name}")
            } else {
                format!("{base}\\{name}")
            };
            dirs.push((path, 0));
            dir_parent.push(parent_idx);
            slot[d] = dirs.len() - 1;
            parent_idx = slot[d];
        }
        if chain.is_empty() {
            slot[id] = DEAD;
        }
    }

    let mut s = Scan {
        root,
        dirs,
        dir_parent,
        files: 0,
        bytes: 0,
        cloud: 0,
        big: Vec::new(),
        top: Vec::new(),
        exts: HashMap::new(),
        records: n,
    };
    let mut heap: BinaryHeap<Reverse<(u64, usize, usize)>> = BinaryHeap::new(); // (size, record, link)
    for id in 0..n {
        let Some(r) = usable(id) else { continue };
        if r.is_dir {
            continue;
        }
        let size = r.size.unwrap_or(0);
        for (link, nm) in r.names.iter().enumerate() {
            let p = slot.get(nm.parent as usize).copied().unwrap_or(DEAD);
            if p >= UNKNOWN {
                continue;
            }
            if is_cloud(r.attrs) {
                s.cloud += size;
                continue;
            }
            s.dirs[p].1 += size;
            s.bytes += size;
            s.files += 1;
            let ext = match nm.name.rfind('.') {
                Some(i) if i > 0 => nm.name[i + 1..].to_lowercase(),
                _ => String::new(),
            };
            *s.exts.entry(ext).or_insert(0) += size;
            if heap.len() < top_n {
                heap.push(Reverse((size, id, link)));
            } else if heap.peek().is_some_and(|m| size > m.0 .0) {
                heap.pop();
                heap.push(Reverse((size, id, link)));
            }
            if size >= big_min {
                let path = join(&s.dirs[p].0, &nm.name);
                s.big
                    .push((path, size, unix_time(r.modified), unix_time(r.created)));
            }
        }
    }
    let mut top: Vec<_> = heap.into_iter().map(|Reverse(x)| x).collect();
    top.sort_unstable_by_key(|x| Reverse(x.0));
    s.top = top
        .into_iter()
        .map(|(size, id, link)| {
            let nm = &table[id].as_ref().unwrap().names[link];
            (size, join(&s.dirs[slot[nm.parent as usize]].0, &nm.name))
        })
        .collect();
    s
}

fn join(dir: &str, name: &str) -> String {
    if dir.ends_with('\\') {
        format!("{dir}{name}")
    } else {
        format!("{dir}\\{name}")
    }
}

fn json_str(out: &mut impl Write, s: &str) -> io::Result<()> {
    out.write_all(b"\"")?;
    for c in s.chars() {
        match c {
            '"' => out.write_all(b"\\\"")?,
            '\\' => out.write_all(b"\\\\")?,
            c if (c as u32) < 0x20 => write!(out, "\\u{:04x}", c as u32)?,
            c => write!(out, "{c}")?,
        }
    }
    out.write_all(b"\"")
}

fn write_json(s: &Scan, elapsed: f64) -> io::Result<()> {
    let mut o = BufWriter::with_capacity(1 << 20, io::stdout().lock());
    o.write_all(b"{\"root\":")?;
    json_str(&mut o, &s.root)?;
    write!(
        o,
        ",\"elapsed\":{elapsed:.3},\"records\":{},\"files\":{},\"bytes\":{},\"cloud\":{}",
        s.records, s.files, s.bytes, s.cloud
    )?;
    o.write_all(b",\"dirs\":[")?;
    for (i, (path, own)) in s.dirs.iter().enumerate() {
        if i > 0 {
            o.write_all(b",")?;
        }
        o.write_all(b"[")?;
        json_str(&mut o, path)?;
        write!(
            o,
            ",{own},{}]",
            if s.dir_parent[i] == usize::MAX {
                -1
            } else {
                s.dir_parent[i] as i64
            }
        )?;
    }
    o.write_all(b"],\"big\":[")?;
    for (i, (path, size, mtime, ctime)) in s.big.iter().enumerate() {
        if i > 0 {
            o.write_all(b",")?;
        }
        o.write_all(b"[")?;
        json_str(&mut o, path)?;
        write!(o, ",{size},{mtime:.0},{ctime:.0}]")?;
    }
    o.write_all(b"],\"top\":[")?;
    for (i, (size, path)) in s.top.iter().enumerate() {
        if i > 0 {
            o.write_all(b",")?;
        }
        write!(o, "[{size},")?;
        json_str(&mut o, path)?;
        o.write_all(b"]")?;
    }
    o.write_all(b"],\"exts\":{")?;
    for (i, (ext, size)) in s.exts.iter().enumerate() {
        if i > 0 {
            o.write_all(b",")?;
        }
        json_str(&mut o, ext)?;
        write!(o, ":{size}")?;
    }
    o.write_all(b"}}\n")?;
    o.flush()
}

fn write_summary(s: &Scan, read_s: f64, total_s: f64) {
    let mut totals: Vec<u64> = s.dirs.iter().map(|d| d.1).collect();
    for i in (1..s.dirs.len()).rev() {
        let p = s.dir_parent[i];
        totals[p] += totals[i]; // parents always come before children in `dirs`
    }
    let gb = |b: u64| b as f64 / (1u64 << 30) as f64;
    println!("records    {}", s.records);
    println!("files      {}", s.files);
    println!("folders    {}", s.dirs.len());
    println!("bytes      {:.2} GB", gb(s.bytes));
    println!("cloud-only {:.2} GB", gb(s.cloud));
    println!("time       {total_s:.2} s (MFT read {read_s:.2} s)");
    println!("largest top-level folders:");
    let mut top: Vec<(u64, &str)> = (1..s.dirs.len())
        .filter(|&i| s.dir_parent[i] == 0)
        .map(|i| (totals[i], s.dirs[i].0.as_str()))
        .collect();
    top.sort_unstable_by_key(|x| Reverse(x.0));
    for (size, path) in top.into_iter().take(8) {
        println!("  {:>9.2} GB  {path}", gb(size));
    }
}

fn main() {
    let opts = match parse_args() {
        Ok(o) => o,
        Err(e) => {
            eprintln!("mapache-scan: {e}");
            std::process::exit(1);
        }
    };
    let t0 = Instant::now();
    let vol = match win::Volume::open(&format!("\\\\.\\{}:", opts.drive)) {
        Ok(v) => v,
        Err(e) => {
            eprintln!(
                "mapache-scan: cannot open volume {}: ({e}); run as administrator",
                opts.drive
            );
            std::process::exit(2);
        }
    };
    let table = match read_mft(&vol) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("mapache-scan: {e}");
            std::process::exit(3);
        }
    };
    let read_s = t0.elapsed().as_secs_f64();
    let scan = build(&table, opts.drive, opts.big_min, opts.top_n);
    let total_s = t0.elapsed().as_secs_f64();
    if opts.summary {
        write_summary(&scan, read_s, total_s);
    } else if let Err(e) = write_json(&scan, total_s) {
        eprintln!("mapache-scan: {e}");
        std::process::exit(4);
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn extended_attribute_flag_is_not_cloud() {
        assert!(!super::is_cloud(0x40000 | 0x20)); // system binary with an EA, archive bit
        assert!(super::is_cloud(0x400000));
        assert!(super::is_cloud(0x1000));
    }
}
