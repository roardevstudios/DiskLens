# DiskLens

DiskLens is an offline disk usage explorer. The Rust desktop rewrite uses [Rune](https://github.com/anomalyco/rune) for its native UI and a parallel filesystem walker for drive scans.

## Build and run

Install the stable Rust toolchain from [rustup.rs](https://rustup.rs/). On Windows, use the default MSVC target and install the Visual Studio C++ Build Tools when rustup requests them.

```powershell
cargo run --release
```

To create a portable executable:

```powershell
cargo build --release
```

The executable is `target\release\disklens.exe`. DiskLens does not need a network connection at runtime. Cargo needs network access the first time it fetches Rune and the Rust crates pinned in `Cargo.lock`.

## Current Rust build

- Scans the selected local root on a named background worker, so filesystem I/O does not run on the UI thread.
- Walks directories concurrently, reports progress as the scan advances, and supports cancellation.
- Summarizes file and folder counts, bytes, file type categories, skipped entries, and the 200 largest files.
- Keeps scan results in memory and works offline.
- Provides Overview, Largest files, File types, Cleanup, Drive health, and Settings screens. Cleanup actions, SMART health, persistence, a directory tree, and the remaining Windows utility pages are still being ported.

The original Python/PySide6 implementation remains in the repository as a behavior reference while the Rust rewrite reaches feature parity. The scanner is designed to keep the interface responsive and use multiple workers; actual speedup depends on the drive, filesystem, and file count, so no fixed 100× speed claim is made without benchmarks on the same hardware.

## Development checks

```sh
cargo fmt --check
cargo test
cargo run -- --snap disklens.png --scene overview --size 1180x780
```

Rune is currently pinned to a specific upstream revision in `Cargo.toml` because Rune is pre-release. Update the revision deliberately and run the checks above before shipping.
