use serde::Serialize;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x08000000;

#[cfg(windows)]
mod win_job {
    use std::ffi::c_void;
    use std::mem::{size_of, zeroed};
    use std::ptr::null_mut;

    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x2000;
    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION: i32 = 9;
    const PROCESS_SET_QUOTA: u32 = 0x0100;
    const PROCESS_TERMINATE: u32 = 0x0001;

    #[repr(C)]
    #[derive(Copy, Clone)]
    struct IoCounters {
        read_operation_count: u64,
        write_operation_count: u64,
        other_operation_count: u64,
        read_transfer_count: u64,
        write_transfer_count: u64,
        other_transfer_count: u64,
    }

    #[repr(C)]
    #[derive(Copy, Clone)]
    struct JobObjectBasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    #[derive(Copy, Clone)]
    struct JobObjectExtendedLimitInformation {
        basic_limit_information: JobObjectBasicLimitInformation,
        io_info: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }

    extern "system" {
        fn CreateJobObjectW(attrs: *mut c_void, name: *const u16) -> *mut c_void;
        fn SetInformationJobObject(
            job: *mut c_void,
            info_class: i32,
            info: *const c_void,
            info_len: u32,
        ) -> i32;
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> *mut c_void;
        fn AssignProcessToJobObject(job: *mut c_void, process: *mut c_void) -> i32;
        fn CloseHandle(handle: *mut c_void) -> i32;
    }

    pub struct JobHandle(usize);

    impl JobHandle {
        pub fn attach(pid: u32) -> Option<Self> {
            unsafe {
                let job = CreateJobObjectW(null_mut(), null_mut());
                if job.is_null() {
                    return None;
                }
                let mut info: JobObjectExtendedLimitInformation = zeroed();
                info.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                if SetInformationJobObject(
                    job,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                    (&info as *const JobObjectExtendedLimitInformation).cast::<c_void>(),
                    size_of::<JobObjectExtendedLimitInformation>() as u32,
                ) == 0
                {
                    CloseHandle(job);
                    return None;
                }
                let proc_handle = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid);
                if proc_handle.is_null() {
                    CloseHandle(job);
                    return None;
                }
                let ok = AssignProcessToJobObject(job, proc_handle);
                CloseHandle(proc_handle);
                if ok == 0 {
                    CloseHandle(job);
                    return None;
                }
                Some(Self(job as usize))
            }
        }
    }

    impl Drop for JobHandle {
        fn drop(&mut self) {
            if self.0 != 0 {
                unsafe {
                    CloseHandle(self.0 as *mut c_void);
                }
                self.0 = 0;
            }
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct SupervisorConnection {
    pub url: String,
    pub token: String,
    pub platform: String,
    pub app_version: String,
}

pub struct SupervisorHandle {
    child: Child,
    port: u16,
    token: String,
    stopped: bool,
    #[cfg(windows)]
    _job: Option<win_job::JobHandle>,
    pub connection: SupervisorConnection,
}

impl SupervisorHandle {
    pub fn spawn() -> Result<Self, String> {
        let (exe, prefix_args, working_dir) = resolve_backend_command()?;

        let mut cmd = Command::new(&exe);
        cmd.args(&prefix_args)
            .arg("--supervisor")
            .arg("--port")
            .arg("0")
            .current_dir(&working_dir)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1");

        // Ensure local loopback HTTP calls bypass any system proxy
        let existing_no_proxy = std::env::var("NO_PROXY")
            .or_else(|_| std::env::var("no_proxy"))
            .unwrap_or_default();
        let no_proxy = if existing_no_proxy.is_empty() {
            "127.0.0.1,localhost".to_string()
        } else {
            format!("{existing_no_proxy},127.0.0.1,localhost")
        };
        cmd.env("NO_PROXY", &no_proxy);
        cmd.env("no_proxy", &no_proxy);

        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("无法启动后台控制服务（{}）：{}", exe.display(), e))?;

        #[cfg(windows)]
        let job = win_job::JobHandle::attach(child.id());

        let stdout = match child.stdout.take() {
            Some(s) => s,
            None => {
                let _ = child.kill();
                let _ = child.wait();
                return Err("无法捕获后台控制服务输出流".to_string());
            }
        };

        let (tx, rx) = mpsc::channel::<Result<(u16, String), String>>();

        thread::spawn(move || {
            let reader = BufReader::new(stdout);
            let mut signalled = false;
            for line_res in reader.lines() {
                let Ok(line) = line_res else { break };
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    continue;
                }
                if !signalled {
                    if let Ok(val) = serde_json::from_str::<serde_json::Value>(trimmed) {
                        let event = val.get("event").and_then(|v| v.as_str()).unwrap_or("");
                        if event == "supervisor-ready" {
                            let port = val.get("port").and_then(|v| v.as_u64()).unwrap_or(0) as u16;
                            let token_file = val
                                .get("token_file")
                                .and_then(|v| v.as_str())
                                .unwrap_or("")
                                .to_string();
                            let _ = tx.send(Ok((port, token_file)));
                            signalled = true;
                        } else if event == "error" {
                            let msg = val
                                .get("message")
                                .and_then(|v| v.as_str())
                                .unwrap_or("supervisor startup error")
                                .to_string();
                            let _ = tx.send(Err(msg));
                            signalled = true;
                        }
                    }
                }
            }
            if !signalled {
                let _ = tx.send(Err("后台控制服务在就绪前意外退出".to_string()));
            }
        });

        let (port, token_file) = match rx.recv_timeout(Duration::from_secs(20)) {
            Ok(Ok(pair)) => pair,
            Ok(Err(msg)) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(msg);
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err("等待后台控制服务启动超时（20s）".to_string());
            }
        };

        if port == 0 {
            let _ = child.kill();
            let _ = child.wait();
            return Err("后台控制服务返回了无效端口 0".to_string());
        }

        let token = match std::fs::read_to_string(&token_file) {
            Ok(s) => s.trim().to_string(),
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("无法读取会话令牌（{}）：{}", token_file, e));
            }
        };

        let platform = if cfg!(target_os = "macos") {
            "darwin"
        } else if cfg!(windows) {
            "win32"
        } else {
            "linux"
        }
        .to_string();

        let connection = SupervisorConnection {
            url: format!("http://127.0.0.1:{port}"),
            token: token.clone(),
            platform,
            app_version: env!("CARGO_PKG_VERSION").to_string(),
        };

        Ok(Self {
            child,
            port,
            token,
            stopped: false,
            #[cfg(windows)]
            _job: job,
            connection,
        })
    }

    pub fn shutdown(&mut self) {
        if self.stopped {
            return;
        }
        self.stopped = true;
        // 1. Politely ask supervisor to stop any active live session, preview overlay, and exit.
        let addr: SocketAddr = ([127, 0, 0, 1], self.port).into();
        if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(800)) {
            let _ = stream.set_read_timeout(Some(Duration::from_millis(1200)));
            let _ = stream.set_write_timeout(Some(Duration::from_millis(800)));
            let req = format!(
                "POST /api/shutdown HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Live-Interpreter-Token: {}\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{{}}",
                self.port, self.token
            );
            let _ = stream.write_all(req.as_bytes());
            let mut sink = [0u8; 256];
            let _ = stream.read(&mut sink);
        }

        // 2. Wait briefly for clean exit
        let deadline = Instant::now() + Duration::from_millis(2500);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = self.child.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(80));
        }

        // 3. Force reap tree if still alive
        #[cfg(windows)]
        {
            let pid = self.child.id();
            let mut kill_cmd = Command::new("taskkill");
            kill_cmd
                .args(["/T", "/F", "/PID", &pid.to_string()])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .creation_flags(CREATE_NO_WINDOW);
            let _ = kill_cmd.status();
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Drop for SupervisorHandle {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn backend_binary_name() -> &'static str {
    if cfg!(windows) {
        "LiveInterpreterBackend.exe"
    } else {
        "LiveInterpreterBackend"
    }
}

fn find_repo_root(start: &Path) -> Option<PathBuf> {
    let mut cur = start.to_path_buf();
    for _ in 0..8 {
        if cur.join("live_interpreter_backend.py").is_file() {
            return Some(cur);
        }
        if !cur.pop() {
            break;
        }
    }
    None
}

fn resolve_backend_command() -> Result<(PathBuf, Vec<String>, PathBuf), String> {
    // 1. Explicit override (tests / custom setups)
    if let Ok(explicit) = std::env::var("LIVE_INTERPRETER_BACKEND") {
        let trimmed = explicit.trim();
        if !trimmed.is_empty() {
            let p = PathBuf::from(trimmed);
            if p.is_file() {
                let cwd = p.parent().unwrap_or_else(|| Path::new(".")).to_path_buf();
                return Ok((p, vec![], cwd));
            }
        }
    }

    let bin_name = backend_binary_name();
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()));

    // 2. Packaged portable / app bundle layout next to the Tauri binary
    if let Some(ref dir) = exe_dir {
        let mut packaged_candidates = vec![
            dir.join("backend").join(bin_name),
            dir.join(bin_name),
        ];
        if cfg!(target_os = "macos") {
            if let Some(contents) = dir.parent() {
                packaged_candidates.insert(
                    0,
                    contents
                        .join("Resources")
                        .join("backend")
                        .join(bin_name),
                );
            }
        }
        for cand in packaged_candidates {
            if cand.is_file() {
                let cwd = dir.clone();
                return Ok((cand, vec![], cwd));
            }
        }
    }

    // 3. Developer workspace layout (walk up from exe_dir or current_dir)
    let repo_root = exe_dir
        .as_deref()
        .and_then(find_repo_root)
        .or_else(|| std::env::current_dir().ok().and_then(|d| find_repo_root(&d)));

    if let Some(root) = repo_root {
        if !cfg!(debug_assertions) {
            let dist_frozen = root
                .join("dist")
                .join("LiveInterpreterBackend")
                .join(bin_name);
            if dist_frozen.is_file() {
                return Ok((dist_frozen, vec![], root));
            }
        }

        let script = root.join("live_interpreter_backend.py");
        let mut python_candidates: Vec<PathBuf> = Vec::new();
        if cfg!(windows) {
            python_candidates.push(root.join(".packenv313").join("Scripts").join("python.exe"));
            python_candidates.push(root.join(".venv").join("Scripts").join("python.exe"));
            if let Some(parent) = root.parent() {
                python_candidates.push(
                    parent
                        .join("live-interpreter")
                        .join(".packenv313")
                        .join("Scripts")
                        .join("python.exe"),
                );
            }
        } else {
            python_candidates.push(root.join(".venv312").join("bin").join("python"));
            python_candidates.push(root.join(".venv").join("bin").join("python"));
        }

        for py in python_candidates {
            if py.is_file() {
                return Ok((py, vec![script.to_string_lossy().into_owned()], root));
            }
        }

        let fallback_py = PathBuf::from(if cfg!(windows) { "python" } else { "python3" });
        return Ok((
            fallback_py,
            vec![script.to_string_lossy().into_owned()],
            root,
        ));
    }

    Err(format!(
        "找不到后台执行程序 {}（已检查应用同级 backend/ 目录与开发工作区）",
        bin_name
    ))
}
