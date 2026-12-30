use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use ignore::{WalkBuilder, WalkState};
use rayon::prelude::*;

#[derive(Clone, Debug)]
pub struct CleanupCandidate {
    pub key: String,
    pub label: String,
    pub path: PathBuf,
}

#[derive(Clone, Debug)]
pub struct DuplicateGroup {
    pub size: u64,
    pub hash: String,
    pub paths: Vec<PathBuf>,
}

#[derive(Clone, Debug)]
pub struct OldFile {
    pub path: PathBuf,
    pub size: u64,
    pub modified_unix: u64,
}

pub fn data_dir() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    #[cfg(not(windows))]
    let base = std::env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".local/share")))
        .unwrap_or_else(std::env::temp_dir);
    let path = base.join("DiskLens");
    let _ = fs::create_dir_all(&path);
    path
}

pub fn cleanup_candidates() -> Vec<CleanupCandidate> {
    let mut candidates = Vec::new();
    let temp = std::env::var_os("TEMP")
        .or_else(|| std::env::var_os("TMP"))
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    add_candidate(&mut candidates, "temp", "User temporary files", temp);
    #[cfg(windows)]
    if let Some(local) = std::env::var_os("LOCALAPPDATA").map(PathBuf::from) {
        for (key, label, relative) in [
            (
                "chrome",
                "Chrome cache",
                "Google/Chrome/User Data/Default/Cache",
            ),
            (
                "edge",
                "Edge cache",
                "Microsoft/Edge/User Data/Default/Cache",
            ),
            ("firefox", "Firefox cache", "Mozilla/Firefox/Profiles"),
            ("inet", "Internet cache", "Microsoft/Windows/INetCache"),
        ] {
            add_candidate(&mut candidates, key, label, local.join(relative));
        }
    }
    #[cfg(not(windows))]
    if let Some(home) = std::env::var_os("HOME").map(PathBuf::from) {
        add_candidate(
            &mut candidates,
            "user-cache",
            "User application cache",
            home.join(".cache"),
        );
    }
    candidates
}

fn add_candidate(out: &mut Vec<CleanupCandidate>, key: &str, label: &str, path: PathBuf) {
    if path.exists() && path.is_dir() {
        out.push(CleanupCandidate {
            key: key.into(),
            label: label.into(),
            path,
        });
    }
}

pub fn measure_path(path: &Path) -> (u64, u64) {
    let mut total = 0_u64;
    let mut files = 0_u64;
    let mut stack = vec![path.to_path_buf()];
    while let Some(current) = stack.pop() {
        let Ok(entries) = fs::read_dir(current) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            let Ok(meta) = fs::symlink_metadata(&path) else {
                continue;
            };
            if meta.file_type().is_symlink() {
                continue;
            }
            if meta.is_dir() {
                stack.push(path);
            } else if meta.is_file() {
                total = total.saturating_add(meta.len());
                files += 1;
            }
        }
    }
    (total, files)
}

/// Move only direct children of an explicitly reviewed target to the OS trash.
pub fn trash_children(path: &Path) -> Result<(u64, u64), String> {
    let normalized = path.canonicalize().map_err(|error| error.to_string())?;
    if !normalized.is_dir() || normalized.parent().is_none() {
        return Err("The cleanup target is not a safe directory.".into());
    }
    let mut moved = 0_u64;
    let mut bytes = 0_u64;
    let entries = fs::read_dir(&normalized).map_err(|error| error.to_string())?;
    for entry in entries.flatten() {
        let item = entry.path();
        let Ok(meta) = fs::symlink_metadata(&item) else {
            continue;
        };
        if meta.file_type().is_symlink() {
            continue;
        }
        let size = if meta.is_file() {
            meta.len()
        } else {
            measure_path(&item).0
        };
        match trash::delete(&item) {
            Ok(()) => {
                moved += 1;
                bytes = bytes.saturating_add(size);
            }
            Err(_) => {}
        }
    }
    Ok((moved, bytes))
}

pub fn find_duplicates(root: &Path, minimum_size: u64) -> Vec<DuplicateGroup> {
    let by_size = Mutex::new(HashMap::<u64, Vec<PathBuf>>::new());
    let walked = AtomicU64::new(0);
    WalkBuilder::new(root)
        .hidden(false)
        .ignore(false)
        .git_ignore(false)
        .git_exclude(false)
        .parents(false)
        .follow_links(false)
        .threads(
            std::thread::available_parallelism()
                .map_or(4, usize::from)
                .clamp(2, 16),
        )
        .build_parallel()
        .run(|| {
            let by_size = &by_size;
            let walked = &walked;
            Box::new(move |entry| {
                let Ok(entry) = entry else {
                    return WalkState::Continue;
                };
                if !entry.file_type().is_some_and(|kind| kind.is_file()) {
                    return WalkState::Continue;
                }
                let Ok(meta) = entry.metadata() else {
                    return WalkState::Continue;
                };
                if meta.len() >= minimum_size {
                    by_size
                        .lock()
                        .unwrap_or_else(|error| error.into_inner())
                        .entry(meta.len())
                        .or_default()
                        .push(entry.path().to_path_buf());
                }
                walked.fetch_add(1, Ordering::Relaxed);
                WalkState::Continue
            })
        });
    let candidate_sets = by_size
        .into_inner()
        .unwrap_or_else(|error| error.into_inner())
        .into_iter()
        .filter(|(_, paths)| paths.len() > 1)
        .map(|(size, paths)| (size, paths))
        .collect::<Vec<_>>();
    candidate_sets
        .par_iter()
        .flat_map_iter(|(size, paths)| {
            let mut hashes = HashMap::<String, Vec<PathBuf>>::new();
            for path in paths {
                if let Some(hash) = full_hash(path) {
                    hashes.entry(hash).or_default().push(path.clone());
                }
            }
            hashes
                .into_iter()
                .filter(|(_, paths)| paths.len() > 1)
                .map(|(hash, paths)| DuplicateGroup {
                    size: *size,
                    hash,
                    paths,
                })
                .collect::<Vec<_>>()
        })
        .collect()
}

fn full_hash(path: &Path) -> Option<String> {
    let mut file = File::open(path).ok()?;
    let mut hasher = blake3::Hasher::new();
    let mut buffer = vec![0_u8; 4 * 1024 * 1024];
    loop {
        let count = file.read(&mut buffer).ok()?;
        if count == 0 {
            break;
        }
        hasher.update(&buffer[..count]);
    }
    Some(hasher.finalize().to_hex().to_string())
}

pub fn find_old_files(root: &Path, minimum_size: u64, days: u64, limit: usize) -> Vec<OldFile> {
    let cutoff = SystemTime::now()
        .checked_sub(std::time::Duration::from_secs(days.saturating_mul(86400)))
        .unwrap_or(UNIX_EPOCH);
    let old = Mutex::new(Vec::new());
    WalkBuilder::new(root)
        .hidden(false)
        .ignore(false)
        .git_ignore(false)
        .git_exclude(false)
        .parents(false)
        .follow_links(false)
        .threads(
            std::thread::available_parallelism()
                .map_or(4, usize::from)
                .clamp(2, 16),
        )
        .build_parallel()
        .run(|| {
            let old = &old;
            Box::new(move |entry| {
                let Ok(entry) = entry else {
                    return WalkState::Continue;
                };
                if !entry.file_type().is_some_and(|kind| kind.is_file()) {
                    return WalkState::Continue;
                }
                let Ok(metadata) = entry.metadata() else {
                    return WalkState::Continue;
                };
                let Ok(modified) = metadata.modified() else {
                    return WalkState::Continue;
                };
                if metadata.len() >= minimum_size && modified <= cutoff {
                    let modified_unix = modified
                        .duration_since(UNIX_EPOCH)
                        .map_or(0, |time| time.as_secs());
                    let mut old = old.lock().unwrap_or_else(|error| error.into_inner());
                    if old.len() < limit {
                        old.push(OldFile {
                            path: entry.path().to_path_buf(),
                            size: metadata.len(),
                            modified_unix,
                        });
                    }
                }
                WalkState::Continue
            })
        });
    let mut result = old.into_inner().unwrap_or_else(|error| error.into_inner());
    result.sort_by(|a, b| b.size.cmp(&a.size));
    result
}

pub fn find_empty_directories(root: &Path, limit: usize) -> Vec<PathBuf> {
    let dirs = Mutex::new(Vec::new());
    WalkBuilder::new(root)
        .hidden(false)
        .ignore(false)
        .git_ignore(false)
        .git_exclude(false)
        .parents(false)
        .follow_links(false)
        .threads(
            std::thread::available_parallelism()
                .map_or(4, usize::from)
                .clamp(2, 16),
        )
        .build_parallel()
        .run(|| {
            let dirs = &dirs;
            Box::new(move |entry| {
                if let Ok(entry) = entry {
                    if entry.file_type().is_some_and(|kind| kind.is_dir()) {
                        dirs.lock()
                            .unwrap_or_else(|error| error.into_inner())
                            .push(entry.path().to_path_buf());
                    }
                }
                WalkState::Continue
            })
        });
    let mut dirs = dirs.into_inner().unwrap_or_else(|error| error.into_inner());
    dirs.sort_by_key(|path| std::cmp::Reverse(path.components().count()));
    dirs.into_iter()
        .filter(|path| {
            fs::read_dir(path)
                .ok()
                .and_then(|mut entries| entries.next())
                .is_none()
        })
        .take(limit)
        .collect()
}

pub fn record_activity(action: &str, detail: &str, bytes: u64) {
    let path = data_dir().join("activity.jsonl");
    if let Ok(mut file) = fs::OpenOptions::new().create(true).append(true).open(path) {
        let record = serde_json::json!({"timestamp": unix_now(), "action": action, "detail": detail, "bytes": bytes});
        let _ = writeln!(file, "{record}");
    }
}

pub fn read_activity(limit: usize) -> Vec<String> {
    let path = data_dir().join("activity.jsonl");
    let Ok(file) = File::open(path) else {
        return Vec::new();
    };
    let mut lines = BufReader::new(file).lines().flatten().collect::<Vec<_>>();
    lines.reverse();
    lines.truncate(limit);
    lines
}

pub fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |duration| duration.as_secs())
}
