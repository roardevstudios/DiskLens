use std::ffi::OsStr;
use std::process::Command;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;
use std::thread;
use std::time::Duration;

use sysinfo::{Disks, ProcessesToUpdate, System};

#[derive(Clone, Debug, Default)]
pub struct ProcessStat {
    pub pid: u32,
    pub name: String,
    pub cpu_percent: f32,
    pub memory_bytes: u64,
}

#[derive(Clone, Debug, Default)]
pub struct VolumeStat {
    pub path: String,
    pub total_bytes: u64,
    pub available_bytes: u64,
}

#[derive(Clone, Debug, Default)]
pub struct HostStats {
    pub cpu_percent: f32,
    pub memory_total: u64,
    pub memory_used: u64,
    pub uptime_seconds: u64,
    pub processes: Vec<ProcessStat>,
    pub volumes: Vec<VolumeStat>,
}

pub fn sample() -> HostStats {
    let mut system = System::new_all();
    system.refresh_all();
    let mut processes = system
        .processes()
        .iter()
        .map(|(pid, process)| ProcessStat {
            pid: pid.as_u32(),
            name: process.name().to_string_lossy().into_owned(),
            cpu_percent: process.cpu_usage(),
            memory_bytes: process.memory(),
        })
        .collect::<Vec<_>>();
    processes.sort_by(|a, b| b.memory_bytes.cmp(&a.memory_bytes));
    processes.truncate(80);
    let disks = Disks::new_with_refreshed_list();
    let volumes = disks
        .list()
        .iter()
        .map(|disk| VolumeStat {
            path: disk.mount_point().to_string_lossy().into_owned(),
            total_bytes: disk.total_space(),
            available_bytes: disk.available_space(),
        })
        .collect();
    HostStats {
        cpu_percent: system.global_cpu_usage(),
        memory_total: system.total_memory(),
        memory_used: system.used_memory(),
        uptime_seconds: System::uptime(),
        processes,
        volumes,
    }
}

pub fn sample_loop(tx: Sender<HostStats>, stop: Arc<AtomicBool>) {
    let mut system = System::new_all();
    let mut disks = Disks::new_with_refreshed_list();
    while !stop.load(Ordering::Relaxed) {
        system.refresh_cpu_all();
        system.refresh_memory();
        system.refresh_processes(ProcessesToUpdate::All, true);
        disks.refresh(true);
        let mut processes = system
            .processes()
            .iter()
            .map(|(pid, process)| ProcessStat {
                pid: pid.as_u32(),
                name: process.name().to_string_lossy().into_owned(),
                cpu_percent: process.cpu_usage(),
                memory_bytes: process.memory(),
            })
            .collect::<Vec<_>>();
        processes.sort_by(|a, b| b.memory_bytes.cmp(&a.memory_bytes));
        processes.truncate(80);
        let snapshot = HostStats {
            cpu_percent: system.global_cpu_usage(),
            memory_total: system.total_memory(),
            memory_used: system.used_memory(),
            uptime_seconds: System::uptime(),
            processes,
            volumes: disks
                .list()
                .iter()
                .map(|disk| VolumeStat {
                    path: disk.mount_point().to_string_lossy().into_owned(),
                    total_bytes: disk.total_space(),
                    available_bytes: disk.available_space(),
                })
                .collect(),
        };
        if tx.send(snapshot).is_err() {
            break;
        }
        for _ in 0..10 {
            if stop.load(Ordering::Relaxed) {
                return;
            }
            thread::sleep(Duration::from_millis(100));
        }
    }
}

pub fn end_process(pid: u32, own_pid: u32, name: &str) -> Result<(), String> {
    const PROTECTED: &[&str] = &[
        "system",
        "system idle process",
        "registry",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "winlogon.exe",
        "services.exe",
        "lsass.exe",
        "svchost.exe",
        "dwm.exe",
        "explorer.exe",
        "disklens",
        "bash",
        "zsh",
        "powershell",
        "pwsh",
        "cmd",
        "taskmgr",
        "securityhealthservice.exe",
    ];
    if pid <= 4
        || pid == own_pid
        || PROTECTED
            .iter()
            .any(|entry| name.eq_ignore_ascii_case(entry))
    {
        return Err("This is a protected process.".into());
    }
    #[cfg(windows)]
    let status = Command::new("taskkill.exe")
        .args(["/PID", &pid.to_string(), "/F"])
        .status();
    #[cfg(not(windows))]
    let status = Command::new(OsStr::new("kill"))
        .args(["-TERM", &pid.to_string()])
        .status();
    status
        .map_err(|error| error.to_string())
        .and_then(|status| {
            if status.success() {
                Ok(())
            } else {
                Err(format!("Process command exited with {status}."))
            }
        })
}
