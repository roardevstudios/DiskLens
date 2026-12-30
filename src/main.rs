#![forbid(unsafe_code)]

mod features;
mod scanner;
mod system;
mod ui;

use rune::AppSpec;

fn main() {
    rune::run(AppSpec {
        poll: Some(ui::poll),
        scenes: &[
            ("overview", |s: &mut ui::AppState| {
                s.screen = ui::Screen::Overview
            }),
            ("largest", |s: &mut ui::AppState| {
                s.screen = ui::Screen::Largest
            }),
            ("light", |s: &mut ui::AppState| s.light = true),
        ],
        ..AppSpec::new("DiskLens", (1180.0, 780.0), ui::AppState::new, ui::view)
    });
}
