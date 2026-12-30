use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, TryRecvError};
use std::thread;
use std::time::Duration;

use rune::tok::type_;
use rune::{Color, Cx, El, Tx, col, el, row, text};

use crate::scanner::{self, FileEntry, ScanEvent, ScanSummary};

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
    Largest,
    Categories,
    Cleanup,
    Health,
    Settings,
}

impl Screen {
    fn title(self) -> &'static str {
        match self {
            Self::Overview => "Overview",
            Self::Largest => "Largest files",
            Self::Categories => "File types",
            Self::Cleanup => "Cleanup",
            Self::Health => "Drive health",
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
}

impl AppState {
    pub fn new() -> Self {
        let drives = scanner::available_roots();
        let active_root = drives
            .first()
            .cloned()
            .unwrap_or_else(|| PathBuf::from("."));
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
}

pub fn poll(state: &mut AppState, _now: f64, tx: &mut Tx) -> bool {
    let mut changed = false;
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
    if state.scanning {
        tx.wake_after(Duration::from_millis(100));
    }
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
        .fill(p.card);
    nav = nav.child(
        row()
            .h(44.0)
            .items_center()
            .gap(10.0)
            .child(el().size(28.0, 28.0).radius(9.0).fill(blue()))
            .child(text("DiskLens").font(type_::TITLE).color(p.ink)),
    );
    nav = nav.child(
        text("STORAGE")
            .font(type_::LABEL)
            .color(p.muted)
            .padding(10.0),
    );
    for (screen, name, glyph) in [
        (Screen::Overview, "Overview", "◫"),
        (Screen::Largest, "Largest files", "▤"),
        (Screen::Categories, "File types", "◒"),
        (Screen::Cleanup, "Cleanup", "✦"),
        (Screen::Health, "Drive health", "♥"),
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
        Screen::Largest => files_page(state, p, body),
        Screen::Categories => categories_page(state, p, body),
        Screen::Cleanup => info_page(
            state,
            p,
            body,
            "Cleanup recommendations",
            "The Rust scanner is ready. Safe cleanup actions are being ported after scan parity is established.",
        ),
        Screen::Health => info_page(
            state,
            p,
            body,
            "Drive health",
            "Drive capacity and scan status are available here. SMART health support is queued for the Windows backend.",
        ),
        Screen::Settings => info_page(
            state,
            p,
            body,
            "Settings",
            "DiskLens runs offline. Scan results are kept in memory in this first Rust build.",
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
