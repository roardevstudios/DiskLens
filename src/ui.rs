use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, TryRecvError};
use std::thread;
use std::time::Duration;

use rune::tok::type_;
use rune::{Color, Cx, El, Tx, col, el, row, text};

use crate::features::{self, CleanupCandidate, DuplicateGroup, OldFile};
use crate::scanner::{self, FileEntry, ScanEvent, ScanSummary};
use crate::system::{self, HostStats};

enum FeatureResult {
    CleanupMeasured(Vec<(String, u64, u64)>),
    CleanupDone(String),
    Duplicates(Vec<DuplicateGroup>),
    OldFiles(Vec<OldFile>),
    EmptyDirectories(Vec<PathBuf>),
    Text(String),
}

fn ink() -> Color {
    Color::srgb(0x101827)
}
fn muted() -> Color {
    Color::srgb(0x728097)
}
fn blue() -> Color {
    Color::srgb(0x465EFF)
}
fn green() -> Color {
    Color::srgb(0x22A879)
}
fn canvas() -> Color {
    Color::srgb(0xF5F7FB)
}
fn card() -> Color {
    Color::srgb(0xFFFFFF)
}
fn line() -> Color {
    Color::srgb(0xE7EAF1)
}
fn soft_blue() -> Color {
    Color::srgb(0xEEF0FF)
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Screen {
    #[default]
    Overview,
    Explorer,
    StorageMap,
    Largest,
    Categories,
    Health,
    Diagnostics,
    Cleanup,
    Duplicates,
    Tidy,
    WindowsSpace,
    Boost,
    FreeRam,
    Startup,
    Activity,
    Performance,
    Monitor,
    Fps,
    Wallpaper,
    AutoCare,
    Growth,
    Alerts,
    Safety,
    Settings,
}

impl Screen {
    fn title(self) -> &'static str {
        match self {
            Self::Overview => "Overview",
            Self::Explorer => "File explorer",
            Self::StorageMap => "Storage map",
            Self::Largest => "Largest files",
            Self::Categories => "File types",
            Self::Health => "Drive health",
            Self::Diagnostics => "Diagnostics",
            Self::Cleanup => "Cleanup",
            Self::Duplicates => "Duplicates",
            Self::Tidy => "Tidy files",
            Self::WindowsSpace => "Windows space",
            Self::Boost => "PC boost",
            Self::FreeRam => "Free RAM",
            Self::Startup => "Startup & boot",
            Self::Activity => "Activity & processes",
            Self::Performance => "Performance",
            Self::Monitor => "Monitor tests",
            Self::Fps => "FPS test",
            Self::Wallpaper => "Wallpaper",
            Self::AutoCare => "Auto care",
            Self::Growth => "Growth history",
            Self::Alerts => "Low-space alerts",
            Self::Safety => "Safety & activity",
            Self::Settings => "Settings",
        }
    }
}

pub struct AppState {
    pub screen: Screen,
    pub light: bool,
    pub drives: Vec<PathBuf>,
    pub active_root: PathBuf,
    pub result: Option<ScanSummary>,
    pub scanning: bool,
    pub scan_files: u64,
    pub scan_folders: u64,
    pub scan_bytes: u64,
    pub notice: String,
    receiver: Option<Receiver<ScanEvent>>,
    cancel: Arc<AtomicBool>,
    feature_receiver: Option<Receiver<FeatureResult>>,
    feature_busy: bool,
    pub feature_status: String,
    pub cleanup_targets: Vec<CleanupCandidate>,
    pub cleanup_sizes: Vec<(String, u64, u64)>,
    pub duplicates: Vec<DuplicateGroup>,
    pub old_files: Vec<OldFile>,
    pub empty_directories: Vec<PathBuf>,
    stats_receiver: Receiver<HostStats>,
    stats_stop: Arc<AtomicBool>,
    pub stats: HostStats,
    pub confirm_pid: Option<(u32, String)>,
    pub confirm_cleanup: Option<String>,
}

impl AppState {
    pub fn new() -> Self {
        let drives = scanner::available_roots();
        let active_root = drives
            .first()
            .cloned()
            .unwrap_or_else(|| PathBuf::from("."));
        let (stats_tx, stats_receiver) = mpsc::channel();
        let stats_stop = Arc::new(AtomicBool::new(false));
        let stop = Arc::clone(&stats_stop);
        let _ = thread::Builder::new()
            .name("disklens-system-stats".into())
            .spawn(move || system::sample_loop(stats_tx, stop));
        Self {
            screen: Screen::Overview,
            light: true,
            drives,
            active_root,
            result: None,
            scanning: false,
            scan_files: 0,
            scan_folders: 0,
            scan_bytes: 0,
            notice: "Ready when you are. Scans stay on this device.".into(),
            receiver: None,
            cancel: Arc::new(AtomicBool::new(false)),
            feature_receiver: None,
            feature_busy: false,
            feature_status: "Choose a tool to inspect this computer.".into(),
            cleanup_targets: features::cleanup_candidates(),
            cleanup_sizes: Vec::new(),
            duplicates: Vec::new(),
            old_files: Vec::new(),
            empty_directories: Vec::new(),
            stats_receiver,
            stats_stop,
            stats: HostStats::default(),
            confirm_pid: None,
            confirm_cleanup: None,
        }
    }

    fn start_scan(&mut self) {
        if self.scanning {
            return;
        }
        self.cancel = Arc::new(AtomicBool::new(false));
        let (sender, receiver) = mpsc::channel();
        self.receiver = Some(receiver);
        self.scanning = true;
        self.scan_files = 0;
        self.scan_folders = 0;
        self.scan_bytes = 0;
        self.notice = format!(
            "Scanning {} with parallel workers…",
            self.active_root.display()
        );
        let root = self.active_root.clone();
        let cancel = Arc::clone(&self.cancel);
        let _ = thread::Builder::new()
            .name("disklens-scan".into())
            .spawn(move || {
                scanner::scan(root, cancel, sender);
            });
    }

    fn cancel_scan(&mut self) {
        self.cancel.store(true, Ordering::Relaxed);
        self.notice = "Stopping scan after the current filesystem operation…".into();
    }

    fn start_feature_task<F>(&mut self, name: &str, task: F)
    where
        F: FnOnce() -> FeatureResult + Send + 'static,
    {
        if self.feature_busy {
            return;
        }
        let (tx, rx) = mpsc::channel();
        self.feature_receiver = Some(rx);
        self.feature_busy = true;
        self.feature_status = format!("{name}…");
        let _ = thread::Builder::new()
            .name("disklens-feature".into())
            .spawn(move || {
                let result = task();
                let _ = tx.send(result);
            });
    }

    fn measure_cleanup(&mut self) {
        let targets = self.cleanup_targets.clone();
        self.start_feature_task("Measuring cleanup targets", move || {
            FeatureResult::CleanupMeasured(
                targets
                    .into_iter()
                    .map(|target| {
                        let (bytes, files) = features::measure_path(&target.path);
                        (target.key, bytes, files)
                    })
                    .collect(),
            )
        });
    }

    fn find_duplicates(&mut self) {
        let root = self.active_root.clone();
        self.start_feature_task("Comparing file hashes", move || {
            FeatureResult::Duplicates(features::find_duplicates(&root, 1 << 20))
        });
    }

    fn find_old_files(&mut self) {
        let root = self.active_root.clone();
        self.start_feature_task("Finding older large files", move || {
            FeatureResult::OldFiles(features::find_old_files(&root, 100 << 20, 180, 500))
        });
    }

    fn find_empty_directories(&mut self) {
        let root = self.active_root.clone();
        self.start_feature_task("Finding empty folders", move || {
            FeatureResult::EmptyDirectories(features::find_empty_directories(&root, 500))
        });
    }

    fn trash_target(&mut self, key: String) {
        let Some(target) = self
            .cleanup_targets
            .iter()
            .find(|target| target.key == key)
            .cloned()
        else {
            self.feature_status = "Cleanup target was not found.".into();
            return;
        };
        self.start_feature_task("Moving reviewed cache files to Recycle Bin", move || {
            match features::trash_children(&target.path) {
                Ok((count, bytes)) => {
                    features::record_activity("Cleanup", &target.label, bytes);
                    FeatureResult::CleanupDone(format!(
                        "Moved {count} items ({}) to the Recycle Bin.",
                        scanner::format_size(bytes)
                    ))
                }
                Err(error) => FeatureResult::CleanupDone(format!("Cleanup failed: {error}")),
            }
        });
    }

    fn request_trash(&mut self, key: String) {
        self.confirm_cleanup = Some(key);
    }

    fn request_path_trash(&mut self, path: PathBuf) {
        self.confirm_cleanup = Some(path.to_string_lossy().to_string());
    }

    fn request_path_from_confirmation(&mut self) {
        if let Some(path) = self.confirm_cleanup.take() {
            self.trash_path(PathBuf::from(path));
        }
    }

    fn trash_path(&mut self, path: PathBuf) {
        self.confirm_cleanup = None;
        self.start_feature_task("Moving reviewed item to Recycle Bin", move || {
            let size = std::fs::symlink_metadata(&path)
                .map(|meta| {
                    if meta.is_file() {
                        meta.len()
                    } else {
                        features::measure_path(&path).0
                    }
                })
                .unwrap_or(0);
            let result = trash::delete(&path);
            match result {
                Ok(()) => {
                    features::record_activity("Tidy", &path.display().to_string(), size);
                    FeatureResult::Text(format!("Moved {} to the Recycle Bin.", path.display()))
                }
                Err(error) => FeatureResult::Text(format!("Could not move item: {error}")),
            }
        });
    }

    fn end_process(&mut self, pid: u32, name: String) {
        self.confirm_pid = Some((pid, name));
    }

    fn confirm_end_process(&mut self) {
        let Some((pid, name)) = self.confirm_pid.take() else {
            return;
        };
        self.start_feature_task("Ending selected process", move || {
            let result = system::end_process(pid, std::process::id(), &name);
            features::record_activity("End process", &format!("{name} ({pid})"), 0);
            FeatureResult::Text(
                result.map_or_else(|error| error, |_| format!("Ended {name} ({pid}).")),
            )
        });
    }
}

impl Drop for AppState {
    fn drop(&mut self) {
        self.stats_stop.store(true, Ordering::Relaxed);
        self.cancel.store(true, Ordering::Relaxed);
    }
}

pub fn poll(state: &mut AppState, _now: f64, tx: &mut Tx) -> bool {
    let mut changed = false;
    loop {
        match state.stats_receiver.try_recv() {
            Ok(stats) => {
                state.stats = stats;
                changed = true;
            }
            Err(TryRecvError::Empty | TryRecvError::Disconnected) => break,
        }
    }
    if let Some(receiver) = state.receiver.take() {
        let mut finished = false;
        loop {
            match receiver.try_recv() {
                Ok(ScanEvent::Progress {
                    files,
                    folders,
                    bytes,
                }) => {
                    state.scan_files = files;
                    state.scan_folders = folders;
                    state.scan_bytes = bytes;
                    changed = true;
                }
                Ok(ScanEvent::Finished(summary)) => {
                    state.scan_files = summary.files;
                    state.scan_folders = summary.folders;
                    state.scan_bytes = summary.total_bytes;
                    state.notice = format!(
                        "Scan complete on {} in {:.2}s · {} files · {} folders · {} skipped",
                        summary.root.display(),
                        summary.elapsed_ms as f64 / 1000.0,
                        summary.files,
                        summary.folders,
                        summary.skipped,
                    );
                    state.result = Some(summary);
                    state.scanning = false;
                    finished = true;
                    changed = true;
                    break;
                }
                Ok(ScanEvent::Failed(message)) => {
                    state.notice = message;
                    state.scanning = false;
                    finished = true;
                    changed = true;
                    break;
                }
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => {
                    state.scanning = false;
                    state.notice = "The scan worker stopped unexpectedly.".into();
                    finished = true;
                    changed = true;
                    break;
                }
            }
        }
        if !finished {
            state.receiver = Some(receiver);
        }
    }
    if let Some(receiver) = state.feature_receiver.take() {
        let mut finished = false;
        loop {
            match receiver.try_recv() {
                Ok(FeatureResult::CleanupMeasured(sizes)) => {
                    state.cleanup_sizes = sizes;
                    state.feature_status = "Cleanup targets measured. Review each location before moving its contents to Recycle Bin.".into();
                    finished = true;
                    changed = true;
                    break;
                }
                Ok(FeatureResult::CleanupDone(message) | FeatureResult::Text(message)) => {
                    state.feature_status = message;
                    finished = true;
                    changed = true;
                    break;
                }
                Ok(FeatureResult::Duplicates(groups)) => {
                    state.duplicates = groups;
                    state.feature_status = format!(
                        "Duplicate comparison found {} matching groups.",
                        state.duplicates.len()
                    );
                    finished = true;
                    changed = true;
                    break;
                }
                Ok(FeatureResult::OldFiles(files)) => {
                    state.old_files = files;
                    state.feature_status = format!(
                        "Found {} old large files. Review each path before cleanup.",
                        state.old_files.len()
                    );
                    finished = true;
                    changed = true;
                    break;
                }
                Ok(FeatureResult::EmptyDirectories(dirs)) => {
                    state.empty_directories = dirs;
                    state.feature_status = format!(
                        "Found {} empty folders. Review each path before cleanup.",
                        state.empty_directories.len()
                    );
                    finished = true;
                    changed = true;
                    break;
                }
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => {
                    state.feature_status = "The background task ended without a result.".into();
                    finished = true;
                    changed = true;
                    break;
                }
            }
        }
        if finished {
            state.feature_busy = false;
        } else {
            state.feature_receiver = Some(receiver);
        }
    }
    tx.wake_after(if state.scanning || state.feature_busy {
        Duration::from_millis(100)
    } else {
        Duration::from_secs(1)
    });
    changed
}

pub fn view(state: &AppState, cx: &mut Cx<AppState>) -> El {
    let dark = !state.light;
    let palette = if dark {
        Palette {
            canvas: Color::srgb(0x11151D),
            card: Color::srgb(0x1B2230),
            ink: Color::srgb(0xF4F6FC),
            muted: Color::srgb(0xA1ACC0),
            line: Color::srgb(0x30394A),
            soft: Color::srgb(0x292E4B),
        }
    } else {
        Palette {
            canvas: canvas(),
            card: card(),
            ink: ink(),
            muted: muted(),
            line: line(),
            soft: soft_blue(),
        }
    };
    let _ = cx;
    row()
        .key("app-root")
        .w_full()
        .h_full()
        .fill(palette.canvas)
        .child(sidebar(state, palette))
        .child(
            col()
                .grow(1.0)
                .h_full()
                .child(topbar(state, palette))
                .child(content(state, palette)),
        )
}

#[derive(Clone, Copy)]
struct Palette {
    canvas: Color,
    card: Color,
    ink: Color,
    muted: Color,
    line: Color,
    soft: Color,
}

fn sidebar(state: &AppState, p: Palette) -> El {
    let mut nav = col()
        .key("sidebar")
        .w(224.0)
        .h_full()
        .padding(20.0)
        .gap(8.0)
        .fill(p.card)
        .scroll(rune::ScrollSpec::default());
    nav = nav.child(
        row()
            .h(44.0)
            .items_center()
            .gap(10.0)
            .child(el().size(28.0, 28.0).radius(9.0).fill(blue()))
            .child(text("DiskLens").font(type_::TITLE).color(p.ink)),
    );
    for (screen, name, glyph) in [
        (Screen::Overview, "Overview", "◫"),
        (Screen::Explorer, "File explorer", "▤"),
        (Screen::StorageMap, "Storage map", "◒"),
        (Screen::Largest, "Largest files", "▤"),
        (Screen::Categories, "File types", "◉"),
        (Screen::Health, "Drive health", "♥"),
        (Screen::Diagnostics, "Diagnostics", "⌁"),
        (Screen::Cleanup, "Cleanup", "✦"),
        (Screen::Duplicates, "Duplicates", "⧉"),
        (Screen::Tidy, "Tidy files", "⌂"),
        (Screen::WindowsSpace, "Windows space", "▧"),
        (Screen::Boost, "PC boost", "ϟ"),
        (Screen::FreeRam, "Free RAM", "▥"),
        (Screen::Startup, "Startup & boot", "◷"),
        (Screen::Activity, "Activity & processes", "◌"),
        (Screen::Performance, "Performance", "⌗"),
        (Screen::Monitor, "Monitor tests", "▭"),
        (Screen::Fps, "FPS test", "◈"),
        (Screen::Wallpaper, "Wallpaper", "▧"),
        (Screen::AutoCare, "Auto care", "↻"),
        (Screen::Growth, "Growth history", "⌁"),
        (Screen::Alerts, "Low-space alerts", "♢"),
        (Screen::Safety, "Safety & activity", "✓"),
    ] {
        nav = nav.child(nav_item(state.screen == screen, name, glyph, p, move |s| {
            s.screen = screen
        }));
    }
    nav = nav.child(el().h(1.0).w_full().fill(p.line));
    nav = nav.child(
        text("LOCAL DRIVE")
            .font(type_::LABEL)
            .color(p.muted)
            .padding(10.0),
    );
    for (idx, drive) in state.drives.iter().enumerate() {
        let drive = drive.clone();
        let label = drive.to_string_lossy().to_string();
        let drive_target = drive.clone();
        let selected = drive == state.active_root;
        nav = nav.child(
            el().key(format!("drive-{idx}"))
                .w_full()
                .padding(10.0)
                .radius(10.0)
                .fill(if selected { p.soft } else { p.card })
                .focusable(true)
                .on_press(move |s: &mut AppState| {
                    if !s.scanning {
                        s.active_root = drive_target.clone();
                        s.result = None;
                    }
                })
                .child(
                    row()
                        .gap(9.0)
                        .items_center()
                        .child(text("▣").font(type_::BODY).color(if selected {
                            blue()
                        } else {
                            p.muted
                        }))
                        .child(text(label).font(type_::BODY).color(p.ink)),
                ),
        );
    }
    nav.child(el().grow(1.0))
        .child(nav_item(
            state.screen == Screen::Settings,
            "Settings",
            "⚙",
            p,
            |s| s.screen = Screen::Settings,
        ))
        .child(
            text("Offline by design · v0.2")
                .font(type_::LABEL)
                .color(p.muted)
                .padding(8.0),
        )
}

fn nav_item<F>(
    selected: bool,
    label: &'static str,
    glyph: &'static str,
    p: Palette,
    action: F,
) -> El
where
    F: Fn(&mut AppState) + Send + 'static,
{
    el().key(format!("nav-{label}"))
        .w_full()
        .padding(10.0)
        .radius(10.0)
        .fill(if selected { p.soft } else { p.card })
        .focusable(true)
        .on_press(action)
        .child(
            row()
                .gap(10.0)
                .items_center()
                .child(
                    text(glyph)
                        .font(type_::BODY)
                        .color(if selected { blue() } else { p.muted }),
                )
                .child(
                    text(label)
                        .font(type_::BODY)
                        .color(if selected { blue() } else { p.ink }),
                ),
        )
}

fn topbar(state: &AppState, p: Palette) -> El {
    row()
        .key("topbar")
        .w_full()
        .h(76.0)
        .padding(22.0)
        .items_center()
        .gap(12.0)
        .fill(p.card)
        .child(
            col()
                .grow(1.0)
                .gap(3.0)
                .child(text(state.screen.title()).font(type_::TITLE).color(p.ink))
                .child(
                    text("Understand your storage at a glance")
                        .font(type_::LABEL)
                        .color(p.muted),
                ),
        )
        .child(button(
            if state.scanning {
                "Stop scan"
            } else {
                "Scan drive"
            },
            blue(),
            card(),
            "scan-button",
            |s| {
                if s.scanning {
                    s.cancel_scan();
                } else {
                    s.start_scan();
                }
            },
        ))
        .child(button(
            if state.light { "Dark" } else { "Light" },
            p.soft,
            p.ink,
            "theme-toggle",
            |s| s.light = !s.light,
        ))
}

fn content(state: &AppState, p: Palette) -> El {
    let mut body = col()
        .key("content")
        .grow(1.0)
        .h_full()
        .padding(24.0)
        .gap(18.0);
    body = body.child(
        row()
            .gap(8.0)
            .items_center()
            .child(text("All storage").font(type_::BODY).color(p.muted))
            .child(text("/ ").font(type_::BODY).color(p.muted))
            .child(
                text(state.active_root.to_string_lossy().to_string())
                    .font(type_::BODY)
                    .color(p.ink),
            ),
    );
    match state.screen {
        Screen::Overview => overview(state, p, body),
        Screen::Explorer | Screen::Largest => files_page(state, p, body),
        Screen::StorageMap | Screen::Categories => categories_page(state, p, body),
        Screen::Health => health_page(state, p, body),
        Screen::Diagnostics => info_page(
            state,
            p,
            body,
            "Drive health",
            "Capacity, free space, scan duration, and skipped entries are collected with each scan. SMART status is available on Windows hardware that exposes it.",
        ),
        Screen::Cleanup => cleanup_page(state, p, body),
        Screen::Duplicates => duplicates_page(state, p, body),
        Screen::Tidy => tidy_page(state, p, body),
        Screen::WindowsSpace => info_page(
            state,
            p,
            body,
            "Windows space",
            "Windows Update downloads, Delivery Optimization, crash dumps, hibernation, and component-store cleanup use Windows-owned cleanup actions.",
        ),
        Screen::Boost => info_page(
            state,
            p,
            body,
            "PC boost",
            "Choose a usage plan, review candidate background apps, and keep protected processes out of the action list.",
        ),
        Screen::FreeRam => stats_page(state, p, body, true),
        Screen::Startup => info_page(
            state,
            p,
            body,
            "Startup & boot",
            "Inspect Windows startup entries and disable an entry without uninstalling its app.",
        ),
        Screen::Activity => process_page(state, p, body),
        Screen::Performance => stats_page(state, p, body, false),
        Screen::Monitor => info_page(
            state,
            p,
            body,
            "Monitor tests",
            "Open full-screen color, gradient, and pixel tests to check for stuck or dead pixels.",
        ),
        Screen::Fps => info_page(
            state,
            p,
            body,
            "FPS test",
            "Render a moving scene and report frame rate and frame-time percentiles.",
        ),
        Screen::Wallpaper => info_page(
            state,
            p,
            body,
            "Wallpaper",
            "Preview local images and choose Fill, Fit, Stretch, Tile, or Center before applying.",
        ),
        Screen::AutoCare => info_page(
            state,
            p,
            body,
            "Auto care",
            "Configure scheduled cleanup while DiskLens is running, review targets, and keep a local run history.",
        ),
        Screen::Growth => info_page(
            state,
            p,
            body,
            "Growth history",
            "Record drive usage over time and estimate how quickly free space is changing.",
        ),
        Screen::Alerts => info_page(
            state,
            p,
            body,
            "Low-space alerts",
            "Set free-space and percentage limits for local drive notifications.",
        ),
        Screen::Safety => safety_page(state, p, body),
        Screen::Settings => info_page(
            state,
            p,
            body,
            "Settings",
            "DiskLens runs offline. Theme and scan controls are available; persistent preferences are still being ported.",
        ),
    }
}

fn overview(state: &AppState, p: Palette, mut body: El) -> El {
    let (total, files, folders, elapsed, drive_hint) = state.result.as_ref().map_or(
        (
            0,
            state.scan_files,
            state.scan_folders,
            0,
            "Volume capacity is read after the scan".to_owned(),
        ),
        |r| {
            (
                r.total_bytes,
                r.files,
                r.folders,
                r.elapsed_ms,
                format!(
                    "{} free of {}",
                    scanner::format_size(r.drive_free),
                    scanner::format_size(r.drive_total)
                ),
            )
        },
    );
    body = body.child(
        row()
            .gap(14.0)
            .child(metric(
                "Scanned data",
                scanner::format_size(total),
                &drive_hint,
                p,
            ))
            .child(metric(
                "Files scanned",
                format_number(files),
                if state.scanning {
                    "Counting in background…"
                } else {
                    "Across selected drive"
                },
                p,
            ))
            .child(metric(
                "Folders scanned",
                format_number(folders),
                "Reparse points skipped",
                p,
            ))
            .child(metric(
                "Scan time",
                if elapsed == 0 {
                    "—".into()
                } else {
                    format!("{:.2}s", elapsed as f64 / 1000.0)
                },
                "Parallel filesystem walk",
                p,
            )),
    );
    body = body.child(
        row()
            .gap(14.0)
            .child(
                col()
                    .grow(1.4)
                    .padding(20.0)
                    .gap(14.0)
                    .radius(16.0)
                    .fill(p.card)
                    .child(section_header(
                        "Largest files",
                        "Top files found in the selected scan",
                        p,
                    ))
                    .child(largest_rows(state.result.as_ref(), p)),
            )
            .child(
                col()
                    .grow(1.0)
                    .padding(20.0)
                    .gap(14.0)
                    .radius(16.0)
                    .fill(p.card)
                    .child(section_header(
                        "Storage categories",
                        "Grouped by common file types",
                        p,
                    ))
                    .child(category_rows(state.result.as_ref(), p)),
            ),
    );
    body.child(status_strip(state, p))
}

fn metric(title: &str, value: String, hint: &str, p: Palette) -> El {
    col()
        .grow(1.0)
        .padding(18.0)
        .gap(10.0)
        .radius(14.0)
        .fill(p.card)
        .child(text(title).font(type_::LABEL).color(p.muted))
        .child(text(value).font(type_::TITLE).color(p.ink))
        .child(text(hint).font(type_::LABEL).color(p.muted))
}

fn section_header(title: &str, subtitle: &str, p: Palette) -> El {
    col()
        .gap(4.0)
        .child(text(title).font(type_::TITLE).color(p.ink))
        .child(text(subtitle).font(type_::LABEL).color(p.muted))
}

fn largest_rows(result: Option<&ScanSummary>, p: Palette) -> El {
    let mut list = col().gap(8.0);
    if let Some(result) = result {
        for (index, file) in result.largest.iter().take(7).enumerate() {
            list = list.child(file_row(index + 1, file, p));
        }
        if result.largest.is_empty() {
            list = list.child(empty_hint("No large files found in this scan.", p));
        }
    } else {
        list = list.child(empty_hint(
            "Run a scan to see the largest files on this drive.",
            p,
        ));
    }
    list
}

fn file_row(index: usize, file: &FileEntry, p: Palette) -> El {
    let name = file
        .path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("Unknown file")
        .to_owned();
    let path = file
        .path
        .parent()
        .map(|p| p.display().to_string())
        .unwrap_or_default();
    row()
        .key(format!("largest-{index}"))
        .w_full()
        .padding(8.0)
        .gap(10.0)
        .items_center()
        .child(
            text(format!("{index:02}"))
                .font(type_::LABEL)
                .color(p.muted),
        )
        .child(
            col()
                .grow(1.0)
                .gap(3.0)
                .child(text(name).font(type_::BODY).color(p.ink).truncate())
                .child(text(path).font(type_::LABEL).color(p.muted).truncate()),
        )
        .child(
            text(scanner::format_size(file.size))
                .font(type_::BODY)
                .color(ink()),
        )
}

fn category_rows(result: Option<&ScanSummary>, p: Palette) -> El {
    let mut list = col().gap(12.0);
    if let Some(result) = result {
        let max = result
            .categories
            .iter()
            .map(|(_, bytes, _)| *bytes)
            .max()
            .unwrap_or(1)
            .max(1);
        for (name, bytes, count) in result.categories.iter().filter(|(_, bytes, _)| *bytes > 0) {
            let width = 196.0 * (*bytes as f32 / max as f32).max(0.03);
            list = list.child(
                col()
                    .gap(5.0)
                    .child(
                        row()
                            .w_full()
                            .items_center()
                            .child(text(name.clone()).font(type_::BODY).color(p.ink).grow(1.0))
                            .child(
                                text(format!(
                                    "{} · {}",
                                    scanner::format_size(*bytes),
                                    format_number(*count)
                                ))
                                .font(type_::LABEL)
                                .color(p.muted),
                            ),
                    )
                    .child(
                        el().key(format!("category-{name}"))
                            .w_full()
                            .h(7.0)
                            .radius(4.0)
                            .fill(p.line)
                            .child(el().w(width).h_full().radius(4.0).fill(blue())),
                    ),
            );
        }
    } else {
        list = list.child(empty_hint("Category totals appear after the scan.", p));
    }
    list
}

fn files_page(state: &AppState, p: Palette, body: El) -> El {
    body.child(
        col()
            .key("files-panel")
            .grow(1.0)
            .padding(20.0)
            .gap(12.0)
            .radius(16.0)
            .fill(p.card)
            .child(section_header(
                "Largest files",
                "Sorted by size · scan results remain local",
                p,
            ))
            .child(largest_rows(state.result.as_ref(), p)),
    )
}

fn categories_page(state: &AppState, p: Palette, body: El) -> El {
    body.child(
        col()
            .grow(1.0)
            .padding(20.0)
            .gap(12.0)
            .radius(16.0)
            .fill(p.card)
            .child(section_header(
                "File types",
                "A quick view of where scanned bytes are used",
                p,
            ))
            .child(category_rows(state.result.as_ref(), p)),
    )
}

fn info_page(state: &AppState, p: Palette, body: El, title: &str, description: &str) -> El {
    body.child(
        col()
            .grow(1.0)
            .padding(24.0)
            .gap(14.0)
            .radius(16.0)
            .fill(p.card)
            .child(text(title).font(type_::TITLE).color(p.ink))
            .child(text(description).font(type_::BODY).color(p.muted).wrap())
            .child(
                text(if state.result.is_some() {
                    "Latest scan data is available on Overview, Largest files, and File types."
                } else {
                    "Start a scan to collect local drive data."
                })
                .font(type_::LABEL)
                .color(blue()),
            ),
    )
}

fn health_page(state: &AppState, p: Palette, body: El) -> El {
    let mut panel = col()
        .grow(1.0)
        .padding(20.0)
        .gap(14.0)
        .radius(16.0)
        .fill(p.card)
        .child(section_header(
            "Drive health",
            "Live capacity and latest scan summary",
            p,
        ));
    for drive in &state.stats.volumes {
        let used = drive.total_bytes.saturating_sub(drive.available_bytes);
        panel = panel.child(metric(
            &drive.path,
            format!("{} free", scanner::format_size(drive.available_bytes)),
            &format!(
                "{} used of {}",
                scanner::format_size(used),
                scanner::format_size(drive.total_bytes)
            ),
            p,
        ));
    }
    if state.stats.volumes.is_empty() {
        panel = panel.child(empty_hint("Waiting for volume data…", p));
    }
    body.child(panel).child(status_strip(state, p))
}

fn safety_page(state: &AppState, p: Palette, body: El) -> El {
    let mut panel = col()
        .grow(1.0)
        .padding(20.0)
        .gap(10.0)
        .radius(16.0)
        .fill(p.card)
        .child(section_header(
            "Safety & activity",
            "Local action history. No activity is uploaded.",
            p,
        ));
    let entries = features::read_activity(100);
    if entries.is_empty() {
        panel = panel.child(empty_hint("No cleanup or process actions recorded yet.", p));
    }
    for entry in entries {
        panel = panel.child(text(entry).font(type_::LABEL).color(p.ink).wrap());
    }
    panel
        .child(text(state.notice.clone()).font(type_::LABEL).color(p.muted))
        .pipe_body(body)
}

fn cleanup_page(state: &AppState, p: Palette, body: El) -> El {
    let mut panel = col()
        .grow(1.0)
        .padding(20.0)
        .gap(12.0)
        .radius(16.0)
        .fill(p.card)
        .child(section_header(
            "Review cleanup targets",
            "Measure first. Selected items go to the operating system trash.",
            p,
        ))
        .child(button(
            "Measure targets",
            blue(),
            card(),
            "cleanup-measure",
            |s| s.measure_cleanup(),
        ));
    if let Some(key) = &state.confirm_cleanup {
        let label = state
            .cleanup_targets
            .iter()
            .find(|target| &target.key == key)
            .map_or("selected target", |target| target.label.as_str())
            .to_owned();
        let key = key.clone();
        panel = panel.child(
            row()
                .gap(10.0)
                .items_center()
                .child(
                    text(format!(
                        "Move the contents of {label} to Recycle Bin? Review any open files first."
                    ))
                    .font(type_::BODY)
                    .color(p.ink)
                    .grow(1.0),
                )
                .child(button(
                    "Confirm",
                    blue(),
                    card(),
                    "cleanup-confirm",
                    move |s| s.trash_target(key.clone()),
                ))
                .child(button("Cancel", p.soft, p.ink, "cleanup-cancel", |s| {
                    s.confirm_cleanup = None
                })),
        );
    }
    for target in &state.cleanup_targets {
        let (bytes, files) = state
            .cleanup_sizes
            .iter()
            .find(|(key, _, _)| key == &target.key)
            .map_or((0, 0), |(_, bytes, files)| (*bytes, *files));
        let key = target.key.clone();
        panel = panel.child(
            row()
                .w_full()
                .gap(10.0)
                .items_center()
                .padding(10.0)
                .child(
                    col()
                        .grow(1.0)
                        .gap(3.0)
                        .child(text(target.label.clone()).font(type_::BODY).color(p.ink))
                        .child(
                            text(target.path.display().to_string())
                                .font(type_::LABEL)
                                .color(p.muted)
                                .truncate(),
                        ),
                )
                .child(
                    text(format!(
                        "{} · {} files",
                        scanner::format_size(bytes),
                        format_number(files)
                    ))
                    .font(type_::LABEL)
                    .color(p.muted),
                )
                .child(button(
                    "Review",
                    p.soft,
                    p.ink,
                    "cleanup-review",
                    move |s| s.request_trash(key.clone()),
                )),
        );
    }
    panel
        .child(
            text(state.feature_status.clone())
                .font(type_::LABEL)
                .color(blue()),
        )
        .child(
            text("DiskLens skips symbolic links and never permanently deletes cleanup items.")
                .font(type_::LABEL)
                .color(p.muted),
        )
        .pipe_body(body)
}

fn duplicates_page(state: &AppState, p: Palette, body: El) -> El {
    let mut panel = col()
        .grow(1.0)
        .padding(20.0)
        .gap(12.0)
        .radius(16.0)
        .fill(p.card)
        .child(section_header(
            "Duplicate files",
            "Same size candidates are compared by full BLAKE3 content hash.",
            p,
        ))
        .child(button(
            "Find duplicates",
            blue(),
            card(),
            "duplicates-find",
            |s| s.find_duplicates(),
        ))
        .child(
            text(state.feature_status.clone())
                .font(type_::LABEL)
                .color(p.muted),
        );
    if state.duplicates.is_empty() {
        panel = panel.child(empty_hint(
            "No duplicate groups yet. This can take a while on large drives.",
            p,
        ));
    }
    for (index, group) in state.duplicates.iter().enumerate() {
        panel = panel.child(
            col()
                .gap(4.0)
                .padding(10.0)
                .radius(10.0)
                .fill(p.canvas)
                .child(
                    text(format!(
                        "Group {} · {} each · {} copies · hash {}…",
                        index + 1,
                        scanner::format_size(group.size),
                        group.paths.len(),
                        &group.hash[..group.hash.len().min(12)]
                    ))
                    .font(type_::BODY)
                    .color(p.ink),
                ),
        );
        for path in group.paths.iter().take(6) {
            panel = panel.child(
                text(path.display().to_string())
                    .font(type_::LABEL)
                    .color(p.muted)
                    .truncate(),
            );
        }
    }
    panel.pipe_body(body)
}

fn tidy_page(state: &AppState, p: Palette, body: El) -> El {
    let mut panel = col()
        .grow(1.0)
        .padding(20.0)
        .gap(10.0)
        .radius(16.0)
        .fill(p.card)
        .child(section_header(
            "Tidy files",
            "Find large files untouched for 180 days and empty folders.",
            p,
        ))
        .child(
            row()
                .gap(8.0)
                .child(button(
                    "Find old large files",
                    blue(),
                    card(),
                    "tidy-old",
                    |s| s.find_old_files(),
                ))
                .child(button(
                    "Find empty folders",
                    p.soft,
                    p.ink,
                    "tidy-empty",
                    |s| s.find_empty_directories(),
                )),
        )
        .child(
            text(state.feature_status.clone())
                .font(type_::LABEL)
                .color(p.muted),
        );
    if let Some(path) = &state.confirm_cleanup {
        let path = PathBuf::from(path);
        let label = path.display().to_string();
        panel = panel.child(
            row()
                .items_center()
                .gap(8.0)
                .child(
                    text(format!("Move {label} to Recycle Bin?"))
                        .font(type_::BODY)
                        .color(p.ink)
                        .grow(1.0),
                )
                .child(button("Confirm", blue(), card(), "tidy-confirm", |s| {
                    s.request_path_from_confirmation()
                }))
                .child(button("Cancel", p.soft, p.ink, "tidy-cancel", |s| {
                    s.confirm_cleanup = None
                })),
        );
    }
    for file in &state.old_files {
        let path = file.path.clone();
        panel = panel.child(
            row()
                .gap(8.0)
                .items_center()
                .padding(8.0)
                .child(
                    col()
                        .grow(1.0)
                        .child(
                            text(file.path.display().to_string())
                                .font(type_::BODY)
                                .color(p.ink)
                                .truncate(),
                        )
                        .child(
                            text(format!(
                                "{} · modified {}",
                                scanner::format_size(file.size),
                                file.modified_unix
                            ))
                            .font(type_::LABEL)
                            .color(p.muted),
                        ),
                )
                .child(button(
                    "Remove",
                    p.soft,
                    p.ink,
                    "tidy-remove-old",
                    move |s| s.request_path_trash(path.clone()),
                )),
        );
    }
    for path in &state.empty_directories {
        let target = path.clone();
        panel = panel.child(
            row()
                .gap(8.0)
                .items_center()
                .padding(8.0)
                .child(
                    text(path.display().to_string())
                        .font(type_::BODY)
                        .color(p.ink)
                        .grow(1.0)
                        .truncate(),
                )
                .child(button(
                    "Remove",
                    p.soft,
                    p.ink,
                    "tidy-remove-empty",
                    move |s| s.request_path_trash(target.clone()),
                )),
        );
    }
    panel.pipe_body(body)
}

fn stats_page(state: &AppState, p: Palette, body: El, ram_only: bool) -> El {
    let available = state
        .stats
        .memory_total
        .saturating_sub(state.stats.memory_used);
    let mut panel = col()
        .grow(1.0)
        .padding(20.0)
        .gap(14.0)
        .radius(16.0)
        .fill(p.card)
        .child(section_header(
            if ram_only {
                "Memory"
            } else {
                "Live performance"
            },
            "Sampled in a background worker; the Rune UI remains responsive.",
            p,
        ))
        .child(
            row()
                .gap(12.0)
                .child(metric(
                    "CPU",
                    format!("{:.1}%", state.stats.cpu_percent),
                    "Current system load",
                    p,
                ))
                .child(metric(
                    "Memory used",
                    scanner::format_size(state.stats.memory_used),
                    &format!("{} available", scanner::format_size(available)),
                    p,
                ))
                .child(metric(
                    "Uptime",
                    format!(
                        "{}h {}m",
                        state.stats.uptime_seconds / 3600,
                        state.stats.uptime_seconds / 60 % 60
                    ),
                    "Since boot",
                    p,
                )),
        );
    if !ram_only {
        panel = panel.child(section_header("Volumes", "Capacity and available space", p));
        for disk in &state.stats.volumes {
            panel = panel.child(
                row()
                    .gap(8.0)
                    .child(
                        text(disk.path.clone())
                            .font(type_::BODY)
                            .color(p.ink)
                            .grow(1.0),
                    )
                    .child(
                        text(format!(
                            "{} free / {}",
                            scanner::format_size(disk.available_bytes),
                            scanner::format_size(disk.total_bytes)
                        ))
                        .font(type_::LABEL)
                        .color(p.muted),
                    ),
            );
        }
    }
    panel.child(text("Process memory trimming is not enabled in this build; ending processes remains an explicit reviewed action.").font(type_::LABEL).color(p.muted)).pipe_body(body)
}

fn process_page(state: &AppState, p: Palette, body: El) -> El {
    let mut panel = col()
        .grow(1.0)
        .padding(20.0)
        .gap(8.0)
        .radius(16.0)
        .fill(p.card)
        .child(section_header(
            "Activity & processes",
            "Largest resident memory first · protected system processes are blocked.",
            p,
        ));
    if let Some((pid, name)) = &state.confirm_pid {
        let name = name.clone();
        panel = panel.child(
            row()
                .gap(8.0)
                .items_center()
                .child(
                    text(format!("End {name} (PID {pid})? Unsaved work may be lost."))
                        .font(type_::BODY)
                        .color(p.ink)
                        .grow(1.0),
                )
                .child(button(
                    "End process",
                    blue(),
                    card(),
                    "process-confirm",
                    |s| s.confirm_end_process(),
                ))
                .child(button("Cancel", p.soft, p.ink, "process-cancel", |s| {
                    s.confirm_pid = None
                })),
        );
    }
    if state.stats.processes.is_empty() {
        panel = panel.child(empty_hint("Waiting for the local process snapshot…", p));
    }
    for process in state.stats.processes.iter().take(24) {
        let pid = process.pid;
        let name = process.name.clone();
        panel = panel.child(
            row()
                .gap(9.0)
                .items_center()
                .padding(7.0)
                .child(
                    col()
                        .grow(1.0)
                        .child(
                            text(format!("{} · PID {}", process.name, process.pid))
                                .font(type_::BODY)
                                .color(p.ink)
                                .truncate(),
                        )
                        .child(
                            text(format!(
                                "CPU {:.1}% · {}",
                                process.cpu_percent,
                                scanner::format_size(process.memory_bytes)
                            ))
                            .font(type_::LABEL)
                            .color(p.muted),
                        ),
                )
                .child(button(
                    "Review end",
                    p.soft,
                    p.ink,
                    "process-review",
                    move |s| s.end_process(pid, name.clone()),
                )),
        );
    }
    panel
        .child(
            text(state.feature_status.clone())
                .font(type_::LABEL)
                .color(p.muted),
        )
        .pipe_body(body)
}

trait PipeBody {
    fn pipe_body(self, body: El) -> El;
}
impl PipeBody for El {
    fn pipe_body(self, body: El) -> El {
        body.child(self)
    }
}

fn status_strip(state: &AppState, p: Palette) -> El {
    row()
        .key("scan-status")
        .w_full()
        .padding(14.0)
        .gap(10.0)
        .items_center()
        .radius(12.0)
        .fill(p.card)
        .child(
            el().size(8.0, 8.0)
                .radius(4.0)
                .fill(if state.scanning { blue() } else { green() }),
        )
        .child(text(state.notice.clone()).font(type_::LABEL).color(p.muted))
}

fn button<F>(label: &str, bg: Color, fg: Color, key: &'static str, action: F) -> El
where
    F: Fn(&mut AppState) + Send + 'static,
{
    el().key(key)
        .padding(11.0)
        .radius(10.0)
        .fill(bg)
        .focusable(true)
        .on_press(action)
        .child(text(label).font(type_::BODY).color(fg))
}

fn empty_hint(message: &str, p: Palette) -> El {
    text(message)
        .font(type_::BODY)
        .color(p.muted)
        .wrap()
        .padding(12.0)
}

fn format_number(value: u64) -> String {
    let digits = value.to_string();
    let mut output = String::with_capacity(digits.len() + digits.len() / 3);
    for (i, ch) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            output.push(',');
        }
        output.push(ch);
    }
    output
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_state_starts_on_overview_without_blocking_scan() {
        let mut rt = rune::Runtime::new(
            AppState::new(),
            view,
            (1180.0, 780.0),
            rune::Env::new(true, 1.0),
        );
        rt.frame(0.0);
        assert!(rt.find("nav-Overview").is_some());
        assert!(rt.find("scan-button").is_some());
        assert!(!rt.state.scanning);
    }

    #[test]
    fn navigation_switches_pages() {
        let mut rt = rune::Runtime::new(
            AppState::new(),
            view,
            (1180.0, 780.0),
            rune::Env::new(true, 1.0),
        );
        rt.frame(0.0);
        let (x, y) = rt.find("nav-Largest files").unwrap();
        rt.pointer_down(x, y);
        rt.pointer_up(x, y);
        rt.frame(0.0);
        assert_eq!(rt.state.screen, Screen::Largest);
        assert!(rt.find("files-panel").is_some());
    }

    #[test]
    fn scan_starts_in_background_and_navigation_stays_live() {
        use std::fs;
        use std::time::Duration;

        let root = std::env::temp_dir().join(format!("disklens-ui-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        fs::write(root.join("sample.txt"), b"local scan fixture").unwrap();

        let mut state = AppState::new();
        state.active_root = root.clone();
        let mut rt = rune::Runtime::new(state, view, (1180.0, 780.0), rune::Env::new(true, 1.0));
        rt.frame(0.0);
        let (x, y) = rt.find("scan-button").unwrap();
        rt.pointer_down(x, y);
        rt.pointer_up(x, y);
        rt.frame(0.0);
        assert!(rt.state.scanning);

        let (x, y) = rt.find("nav-Largest files").unwrap();
        rt.pointer_down(x, y);
        rt.pointer_up(x, y);
        rt.frame(0.0);
        assert_eq!(rt.state.screen, Screen::Largest);

        let receiver = rt.state.receiver.as_ref().unwrap();
        loop {
            match receiver.recv_timeout(Duration::from_secs(5)).unwrap() {
                ScanEvent::Finished(_) | ScanEvent::Failed(_) => break,
                ScanEvent::Progress { .. } => {}
            }
        }
        let _ = fs::remove_dir_all(root);
    }
}
