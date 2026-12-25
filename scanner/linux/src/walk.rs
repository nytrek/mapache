//! Parallel folder walk. Keep the rules in step with mapache/core/scan.py.
use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap, HashSet};
use std::ffi::{OsStr, OsString};
use std::fs;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::MetadataExt;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering::Relaxed};
use std::sync::{Condvar, Mutex};
use std::thread;
use std::time::Duration;

#[derive(Default)]
pub struct Options {
    pub root: PathBuf,
    pub skip_paths: HashSet<PathBuf>,
    pub skip_names: HashSet<OsString>,
    pub big_min: u64,
    pub top: usize,
}

pub struct Dir {
    pub id: usize,
    pub parent: Option<usize>, // None only for the root
    pub name: OsString,
    pub own: u64,   // bytes of its direct files
    pub total: u64, // plus everything below
    pub denied: bool,
}

pub struct Big {
    pub dir: usize,
    pub name: OsString,
    pub size: u64, // apparent size: identical files must have the same one
    pub mtime: (i64, i64),
    pub ctime: (i64, i64),
}

#[derive(Default)]
pub struct Scan {
    pub dirs: Vec<Dir>, // sorted by id: a parent always comes before its children
    pub skipped: Vec<(usize, OsString)>,
    pub big: Vec<Big>,
    pub top: Vec<(u64, usize, OsString)>,
    pub exts: HashMap<Vec<u8>, u64>,
    pub files: u64,
    pub bytes: u64,
}

struct Job {
    id: usize,
    parent: Option<usize>,
    path: PathBuf,
}

struct Queue {
    jobs: Vec<Job>,
    pending: usize, // queued or being processed
}

struct Shared<'a> {
    opts: &'a Options,
    queue: Mutex<Queue>,
    ready: Condvar,
    next_id: AtomicUsize,
    files: AtomicU64,
    bytes: AtomicU64,
    links: Mutex<HashSet<(u64, u64)>>,
    stop: AtomicBool,
}

type Heap = BinaryHeap<Reverse<(u64, usize, OsString)>>;

/// Lowercase extension without the dot; empty for none and for names like `.bashrc`.
pub fn extension(name: &OsStr) -> Vec<u8> {
    let b = name.as_bytes();
    match b.iter().rposition(|&c| c == b'.') {
        Some(i) if i > 0 => match std::str::from_utf8(&b[i + 1..]) {
            Ok(s) => s.to_lowercase().into_bytes(),
            Err(_) => b[i + 1..].to_ascii_lowercase(),
        },
        _ => Vec::new(),
    }
}

fn worker(sh: &Shared) -> (Scan, Heap) {
    let mut out = Scan::default();
    let mut heap = Heap::new();
    let mut found = Vec::new();
    loop {
        let job = {
            let mut q = sh.queue.lock().unwrap();
            loop {
                if q.pending == 0 || sh.stop.load(Relaxed) {
                    return (out, heap);
                }
                match q.jobs.pop() {
                    Some(j) => break j,
                    None => q = sh.ready.wait(q).unwrap(),
                }
            }
        };
        visit(sh, job, &mut out, &mut heap, &mut found);
        let mut q = sh.queue.lock().unwrap();
        q.pending += found.len();
        q.pending -= 1;
        let wake = q.pending == 0 || found.len() > 1;
        q.jobs.append(&mut found);
        drop(q);
        if wake {
            sh.ready.notify_all();
        } else {
            sh.ready.notify_one();
        }
    }
}

fn visit(sh: &Shared, job: Job, out: &mut Scan, heap: &mut Heap, found: &mut Vec<Job>) {
    let o = sh.opts;
    let (mut own, mut files, mut denied) = (0u64, 0u64, false);
    match fs::read_dir(&job.path) {
        Err(_) => denied = true,
        Ok(entries) => {
            for e in entries {
                let Ok(e) = e else {
                    denied = true;
                    break;
                };
                let Ok(md) = e.metadata() else { continue }; // does not follow symlinks
                let kind = md.file_type();
                if kind.is_symlink() {
                    continue;
                }
                let name = e.file_name();
                if kind.is_dir() {
                    let path = e.path();
                    if o.skip_names.contains(&name) || o.skip_paths.contains(&path) {
                        out.skipped.push((job.id, name));
                    } else {
                        let id = sh.next_id.fetch_add(1, Relaxed);
                        found.push(Job {
                            id,
                            parent: Some(job.id),
                            path,
                        });
                    }
                    continue;
                }
                if md.nlink() > 1 && !sh.links.lock().unwrap().insert((md.dev(), md.ino())) {
                    continue; // another name of a file already counted
                }
                let size = md.blocks() * 512; // space on disk, like du
                own += size;
                files += 1;
                *out.exts.entry(extension(&name)).or_default() += size;
                if md.len() >= o.big_min {
                    out.big.push(Big {
                        dir: job.id,
                        name: name.clone(),
                        size: md.len(),
                        mtime: (md.mtime(), md.mtime_nsec()),
                        ctime: (md.ctime(), md.ctime_nsec()),
                    });
                }
                if heap.len() < o.top || heap.peek().is_some_and(|m| size > m.0 .0) {
                    heap.push(Reverse((size, job.id, name)));
                    if heap.len() > o.top {
                        heap.pop();
                    }
                }
            }
        }
    }
    sh.files.fetch_add(files, Relaxed);
    sh.bytes.fetch_add(own, Relaxed);
    let name = match job.parent {
        None => job.path.into_os_string(),
        Some(_) => job
            .path
            .file_name()
            .map(OsStr::to_os_string)
            .unwrap_or_else(|| OsString::from_vec(vec![])),
    };
    out.dirs.push(Dir {
        id: job.id,
        parent: job.parent,
        name,
        own,
        total: own,
        denied,
    });
}

/// Add each folder to its parent. Children come after parents, so one backwards pass is enough.
fn add_up(dirs: &mut [Dir]) {
    for i in (1..dirs.len()).rev() {
        if let Some(p) = dirs[i].parent {
            dirs[p].total += dirs[i].total;
        }
    }
}

/// Walk `opts.root`. Cancels and yields None when `progress` returns false.
pub fn scan(opts: &Options, progress: impl Fn(u64, u64) -> bool) -> Option<Scan> {
    let cpus = thread::available_parallelism().map_or(4, |n| n.get());
    let root = Job {
        id: 0,
        parent: None,
        path: opts.root.clone(),
    };
    let sh = Shared {
        opts,
        queue: Mutex::new(Queue {
            jobs: vec![root],
            pending: 1,
        }),
        ready: Condvar::new(),
        next_id: AtomicUsize::new(1),
        files: AtomicU64::new(0),
        bytes: AtomicU64::new(0),
        links: Mutex::new(HashSet::new()),
        stop: AtomicBool::new(false),
    };
    let mut all = Scan::default();
    let mut top = Vec::new();
    thread::scope(|s| {
        let workers: Vec<_> = (0..(cpus * 2).clamp(2, 32))
            .map(|_| s.spawn(|| worker(&sh)))
            .collect();
        let mut tick = 0u32;
        while !workers.iter().all(|w| w.is_finished()) {
            thread::sleep(Duration::from_millis(5));
            tick += 1;
            if tick.is_multiple_of(20) && !progress(sh.files.load(Relaxed), sh.bytes.load(Relaxed))
            {
                sh.stop.store(true, Relaxed);
                let _q = sh.queue.lock().unwrap();
                sh.ready.notify_all();
            }
        }
        for w in workers {
            let (part, heap) = w.join().unwrap();
            all.dirs.extend(part.dirs);
            all.skipped.extend(part.skipped);
            all.big.extend(part.big);
            for (k, v) in part.exts {
                *all.exts.entry(k).or_default() += v;
            }
            top.extend(heap.into_iter().map(|r| r.0));
        }
    });
    if sh.stop.load(Relaxed) {
        return None;
    }
    all.dirs.sort_unstable_by_key(|d| d.id);
    add_up(&mut all.dirs);
    top.sort_unstable_by(|a, b| b.cmp(a));
    top.truncate(opts.top);
    all.top = top;
    all.files = sh.files.into_inner();
    all.bytes = sh.bytes.into_inner();
    Some(all)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;
    use std::path::Path;

    fn tmp(name: &str) -> PathBuf {
        let p = std::env::temp_dir().join(format!("mapache-scan-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&p);
        fs::create_dir_all(&p).unwrap();
        p
    }

    fn run(root: &Path, skip: &[&str]) -> Scan {
        let o = Options {
            root: root.to_path_buf(),
            skip_names: skip.iter().map(OsString::from).collect(),
            big_min: 10_000,
            top: 2,
            ..Default::default()
        };
        scan(&o, |_, _| true).unwrap()
    }

    #[test]
    fn counts_hard_links_once_and_ignores_symlinks() {
        let r = tmp("links");
        fs::write(r.join("a.BIN"), vec![1u8; 20_000]).unwrap();
        fs::hard_link(r.join("a.BIN"), r.join("b.BIN")).unwrap();
        symlink("/usr", r.join("usr")).unwrap();
        let s = run(&r, &[]);
        assert_eq!((s.files, s.dirs.len(), s.big.len()), (1, 1, 1));
        assert_eq!(s.exts.keys().collect::<Vec<_>>(), [&b"bin".to_vec()]);
        fs::remove_dir_all(r).unwrap();
    }

    #[test]
    fn skips_names_and_keeps_parents_first() {
        let r = tmp("tree");
        for i in 0..50 {
            fs::create_dir_all(r.join(format!("d{i}/x/y"))).unwrap();
        }
        fs::write(r.join("d7/x/y/f"), vec![1u8; 9000]).unwrap();
        fs::create_dir_all(r.join(".snapshots/1")).unwrap();
        let s = run(&r, &[".snapshots"]);
        assert_eq!((s.dirs.len(), s.skipped.len()), (151, 1));
        for (i, d) in s.dirs.iter().enumerate() {
            assert_eq!(d.id, i);
            assert!(d.parent.map_or(i == 0, |p| p < i));
        }
        assert_eq!(s.dirs[0].total, s.bytes);
        fs::remove_dir_all(r).unwrap();
    }

    #[test]
    fn cancels_when_nobody_listens() {
        let o = Options {
            root: "/usr".into(),
            top: 1,
            ..Default::default()
        };
        // either it finished before the first progress report or it was cancelled: it must return
        let _ = scan(&o, |_, _| false);
    }

    #[test]
    fn extensions() {
        for (name, want) in [
            ("a.TAR.GZ", "gz"),
            (".bashrc", ""),
            ("none", ""),
            ("x.", ""),
            ("ñ.Ñ", "ñ"),
        ] {
            assert_eq!(extension(OsStr::new(name)), want.as_bytes(), "{name}");
        }
    }
}
