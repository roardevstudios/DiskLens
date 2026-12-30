use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::time::Instant;

use fs2::available_space;
use ignore::{WalkBuilder, WalkState};

const TOP_LIMIT: usize = 200;
const MIN_VISIBLE_FILE: u64 = 128 * 1024;

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct FileEntry {
    pub size: u64,
    pub path: PathBuf,
}

impl Ord for FileEntry {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        self.size
            .cmp(&other.size)
            .then_with(|| self.path.cmp(&other.path))
    }
}

impl PartialOrd for FileEntry {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

#[derive(Clone, Debug, Default)]
pub struct ScanSummary {
    pub root: PathBuf,
    pub total_bytes: u64,
    pub files: u64,
    pub folders: u64,
    pub skipped: u64,
    pub largest: Vec<FileEntry>,
    pub categories: Vec<(String, u64, u64)>,
    pub elapsed_ms: u128,
    pub drive_total: u64,
    pub drive_free: u64,
}

#[derive(Clone, Debug)]
pub enum ScanEvent {
    Progress {
        files: u64,
        folders: u64,
        bytes: u64,
    },
    Finished(ScanSummary),
    Failed(String),
}

#[derive(Default)]
struct Shared {
    files: AtomicU64,
    folders: AtomicU64,
    bytes: AtomicU64,
    skipped: AtomicU64,
    category_files: [AtomicU64; 7],
    category_bytes: [AtomicU64; 7],
    largest: Mutex<BinaryHeap<Reverse<FileEntry>>>,
}

pub fn scan(root: PathBuf, cancel: Arc<AtomicBool>, events: Sender<ScanEvent>) {
    let started = Instant::now();
    let total = fs2::total_space(&root).unwrap_or_default();
    let free = available_space(&root).unwrap_or_default();
    let shared = Arc::new(Shared::default());
    let workers = std::thread::available_parallelism()
        .map_or(4, usize::from)
        .clamp(2, 16);
    let shared_for_walk = Arc::clone(&shared);
    let cancel_for_walk = Arc::clone(&cancel);
    let progress_tx = events.clone();

    WalkBuilder::new(&root)
        .hidden(false)
        .ignore(false)
        .git_ignore(false)
        .git_exclude(false)
        .parents(false)
        .follow_links(false)
        .threads(workers)
        .build_parallel()
        .run(|| {
            let shared = Arc::clone(&shared_for_walk);
            let cancel = Arc::clone(&cancel_for_walk);
            let progress_tx = progress_tx.clone();
            let mut walked = 0_u64;
            let mut last_reported = 0_u64;
            let mut last_reported_at = Instant::now();
            Box::new(move |entry| {
                if cancel.load(Ordering::Relaxed) {
                    return WalkState::Quit;
                }
                let entry = match entry {
                    Ok(entry) => entry,
                    Err(_) => {
                        shared.skipped.fetch_add(1, Ordering::Relaxed);
                        return WalkState::Continue;
                    }
                };
                walked += 1;
                let kind = entry.file_type();
                if kind.is_some_and(|kind| kind.is_symlink()) {
                    return WalkState::Continue;
                }
                if kind.is_some_and(|kind| kind.is_dir()) {
                    shared.folders.fetch_add(1, Ordering::Relaxed);
                } else if kind.is_some_and(|kind| kind.is_file()) {
                    match entry.metadata() {
                        Ok(metadata) => {
                            let size = metadata.len();
                            let index = category_index(entry.path());
                            shared.files.fetch_add(1, Ordering::Relaxed);
                            shared.bytes.fetch_add(size, Ordering::Relaxed);
                            shared.category_files[index].fetch_add(1, Ordering::Relaxed);
                            shared.category_bytes[index].fetch_add(size, Ordering::Relaxed);
                            if size >= MIN_VISIBLE_FILE {
                                let mut largest =
                                    shared.largest.lock().unwrap_or_else(|e| e.into_inner());
                                let file = FileEntry {
                                    size,
                                    path: entry.path().to_path_buf(),
                                };
                                if largest.len() < TOP_LIMIT {
                                    largest.push(Reverse(file));
                                } else if largest.peek().is_some_and(|smallest| file > smallest.0) {
                                    largest.pop();
                                    largest.push(Reverse(file));
                                }
                            }
                        }
                        Err(_) => {
                            shared.skipped.fetch_add(1, Ordering::Relaxed);
                        }
                    }
                }
                if walked >= last_reported + 1_000
                    || (walked % 256 == 0
                        && last_reported_at.elapsed() >= std::time::Duration::from_millis(250))
                {
                    last_reported = walked;
                    last_reported_at = Instant::now();
                    let count = shared.files.load(Ordering::Relaxed);
                    let _ = progress_tx.send(ScanEvent::Progress {
                        files: count,
                        folders: shared.folders.load(Ordering::Relaxed),
                        bytes: shared.bytes.load(Ordering::Relaxed),
                    });
                }
                WalkState::Continue
            })
        });

    if cancel.load(Ordering::Relaxed) {
        let _ = events.send(ScanEvent::Failed("Scan cancelled".into()));
        return;
    }
    let mut largest = shared
        .largest
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .drain()
        .map(|file| file.0)
        .collect::<Vec<_>>();
    largest.sort_by(|a, b| b.size.cmp(&a.size));
    let names = [
        "Applications",
        "Caches",
        "Video",
        "Images",
        "Documents",
        "System",
        "Other",
    ];
    let categories = names
        .iter()
        .enumerate()
        .map(|(i, name)| {
            (
                (*name).to_owned(),
                shared.category_bytes[i].load(Ordering::Relaxed),
                shared.category_files[i].load(Ordering::Relaxed),
            )
        })
        .collect();
    let summary = ScanSummary {
        root,
        total_bytes: shared.bytes.load(Ordering::Relaxed),
        files: shared.files.load(Ordering::Relaxed),
        folders: shared.folders.load(Ordering::Relaxed),
        skipped: shared.skipped.load(Ordering::Relaxed),
        largest,
        categories,
        elapsed_ms: started.elapsed().as_millis(),
        drive_total: total,
        drive_free: free,
    };
    let _ = events.send(ScanEvent::Finished(summary));
}

pub fn available_roots() -> Vec<PathBuf> {
    #[cfg(windows)]
    {
        let roots = (b'A'..=b'Z')
            .map(|letter| PathBuf::from(format!("{}:\\", letter as char)))
            .filter(|root| root.exists())
            .collect::<Vec<_>>();
        if roots.is_empty() {
            vec![PathBuf::from("C:\\")]
        } else {
            roots
        }
    }
    #[cfg(not(windows))]
    {
        vec![std::env::current_dir().unwrap_or_else(|_| PathBuf::from("/"))]
    }
}

fn category_index(path: &Path) -> usize {
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    let name = path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if ["exe", "msi", "appx", "msix"].contains(&ext.as_str()) {
        0
    } else if name.contains("cache") || name.contains("temp") || ext == "tmp" {
        1
    } else if ["mp4", "mkv", "mov", "avi", "webm"].contains(&ext.as_str()) {
        2
    } else if ["png", "jpg", "jpeg", "gif", "webp", "bmp", "heic"].contains(&ext.as_str()) {
        3
    } else if ["pdf", "doc", "docx", "txt", "rtf", "md", "odt"].contains(&ext.as_str()) {
        4
    } else if name.starts_with("windows") || name == "pagefile.sys" || name == "hiberfil.sys" {
        5
    } else {
        6
    }
}

pub fn format_size(bytes: u64) -> String {
    const UNITS: [&str; 5] = ["B", "KB", "MB", "GB", "TB"];
    let mut amount = bytes as f64;
    let mut unit = 0;
    while amount >= 1024.0 && unit < UNITS.len() - 1 {
        amount /= 1024.0;
        unit += 1;
    }
    if unit == 0 {
        format!("{bytes} B")
    } else {
        format!("{amount:.1} {}", UNITS[unit])
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::io::Write;

    #[test]
    fn parallel_scan_collects_file_totals_and_largest_paths() {
        let root = std::env::temp_dir().join(format!("disklens-scan-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("nested")).unwrap();
        fs::File::create(root.join("small.txt"))
            .unwrap()
            .write_all(b"small")
            .unwrap();
        fs::File::create(root.join("nested/video.mp4"))
            .unwrap()
            .write_all(&vec![4u8; 200_000])
            .unwrap();
        let (tx, rx) = std::sync::mpsc::channel();
        scan(root.clone(), Arc::new(AtomicBool::new(false)), tx);
        let mut finished = None;
        for event in rx {
            if let ScanEvent::Finished(summary) = event {
                finished = Some(summary);
                break;
            }
        }
        let summary = finished.unwrap();
        assert_eq!(summary.files, 2);
        assert_eq!(summary.total_bytes, 200_005);
        assert_eq!(
            summary.largest.first().unwrap().path,
            root.join("nested/video.mp4")
        );
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn size_formatter_uses_binary_units() {
        assert_eq!(format_size(1024), "1.0 KB");
        assert_eq!(format_size(0), "0 B");
    }
}
