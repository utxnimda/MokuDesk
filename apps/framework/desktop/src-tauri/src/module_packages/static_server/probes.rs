use super::*;

#[derive(Default)]
pub(super) struct ListenerProbe {
    pub(super) returns: std::sync::atomic::AtomicUsize,
    pub(super) accepts: std::sync::atomic::AtomicUsize,
}

struct Fixture(PathBuf);

impl Fixture {
    fn new() -> Self {
        let root = std::env::temp_dir().join(format!("opendesk-assets-{}", uuid::Uuid::new_v4()));
        fs::create_dir(&root).unwrap();
        fs::write(root.join("index.html"), [b'a'; 4096]).unwrap();
        Self(root)
    }

    fn start(&self) -> StaticServer {
        StaticServer::start(self.0.clone(), "index.html").unwrap()
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn request(server: &StaticServer, url: &str, method: &str) -> TcpStream {
    let path = tauri::Url::parse(url).unwrap();
    let mut client = TcpStream::connect(server.address).unwrap();
    client
        .set_read_timeout(Some(Duration::from_secs(3)))
        .unwrap();
    write!(
        client,
        "{method} {} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n\r\n",
        path.path(),
        server.address
    )
    .unwrap();
    client
}

fn get(server: &StaticServer) {
    let mut reply = String::new();
    request(server, server.url(), "GET")
        .read_to_string(&mut reply)
        .unwrap();
    assert!(reply.starts_with("HTTP/1.1 200"));
    assert_eq!(reply.split_once("\r\n\r\n").unwrap().1.len(), 4096);
}

#[test]
fn idle_listeners_do_not_wake_up_to_poll() {
    let root = Fixture::new();
    let server = root.start();
    get(&server);
    let before = server.probe.returns.load(Ordering::Relaxed);
    thread::sleep(Duration::from_millis(150));
    assert_eq!(server.probe.returns.load(Ordering::Relaxed), before);
}

fn hold_request(server: &StaticServer) -> TcpStream {
    let previous = server.probe.accepts.load(Ordering::Relaxed);
    let mut client = TcpStream::connect(server.address).unwrap();
    client.write_all(b"GET /").unwrap();
    let deadline = Instant::now() + Duration::from_secs(1);
    while server.probe.accepts.load(Ordering::Relaxed) == previous {
        assert!(
            Instant::now() < deadline,
            "listener did not accept partial request"
        );
        thread::sleep(Duration::from_millis(2));
    }
    client
}

#[test]
fn partial_request_does_not_block_an_independent_asset() {
    let root = Fixture::new();
    let server = root.start();
    let _partial = hold_request(&server);
    let mut ready = request(&server, server.url(), "HEAD");
    ready.set_read_timeout(Some(REQUEST_TIMEOUT / 2)).unwrap();
    let mut reply = String::new();
    ready
        .read_to_string(&mut reply)
        .expect("HEAD blocked by an unfinished request");
    assert!(reply.starts_with("HTTP/1.1 200"));
    assert!(reply.contains("Content-Length: 4096\r\n"));
    assert!(reply.ends_with("\r\n\r\n"));
}

#[test]
fn independent_instances_reject_each_others_prefix_and_stop_while_busy() {
    let root = Fixture::new();
    let a = root.start();
    let b = root.start();
    let mut reply = String::new();
    request(&a, b.url(), "GET")
        .read_to_string(&mut reply)
        .unwrap();
    assert!(reply.starts_with("HTTP/1.1 404"));
    let address = a.address;
    let _partial = hold_request(&a);
    let _queued = TcpStream::connect(address).unwrap();
    let started = Instant::now();
    drop(a);
    assert!(started.elapsed() < REQUEST_TIMEOUT / 2);
    assert!(TcpStream::connect_timeout(&address, Duration::from_millis(100)).is_err());
    get(&b);
}

#[test]
fn saturated_server_leaves_excess_connections_in_the_backlog_and_stops() {
    // This owner may itself be running on an async host. Closing the server must
    // not need another poll of the host runtime.
    let host = tokio::runtime::Builder::new_current_thread()
        .build()
        .unwrap();
    host.block_on(async {
        let root = Fixture::new();
        let server = root.start();
        let _one = hold_request(&server);
        let _two = hold_request(&server);
        let _third = request(&server, server.url(), "GET");
        thread::sleep(Duration::from_millis(100));
        assert_eq!(server.probe.accepts.load(Ordering::Relaxed), 2);
        let started = Instant::now();
        drop(server);
        assert!(started.elapsed() < REQUEST_TIMEOUT / 2);
    });
}

#[cfg(windows)]
fn process_cpu() -> Duration {
    use windows_sys::Win32::{
        Foundation::FILETIME,
        System::Threading::{GetCurrentProcess, GetProcessTimes},
    };
    let (mut created, mut exited, mut kernel, mut user) = (
        FILETIME::default(),
        FILETIME::default(),
        FILETIME::default(),
        FILETIME::default(),
    );
    // SAFETY: current-process pseudo-handle and four independent, writable FILETIMEs.
    assert_ne!(
        unsafe {
            GetProcessTimes(
                GetCurrentProcess(),
                &mut created,
                &mut exited,
                &mut kernel,
                &mut user,
            )
        },
        0
    );
    let ticks = |v: FILETIME| (u64::from(v.dwHighDateTime) << 32) | u64::from(v.dwLowDateTime);
    Duration::from_nanos((ticks(kernel) + ticks(user)) * 100)
}

#[cfg(windows)]
#[test]
#[ignore = "diagnostic: run this test alone for process-wide idle CPU accounting"]
fn measure_static_servers() {
    let root = Fixture::new();
    for count in [0, 1, 4] {
        let servers: Vec<_> = (0..count).map(|_| root.start()).collect();
        for server in &servers {
            get(server);
        }
        let returns = || {
            servers
                .iter()
                .map(|s| s.probe.returns.load(Ordering::Relaxed))
                .sum::<usize>()
        };
        let start_count = returns();
        let cpu = process_cpu();
        let start = Instant::now();
        thread::sleep(Duration::from_secs(2));
        let elapsed = start.elapsed();
        let cpu = process_cpu() - cpu;
        println!(
            "E01 servers={count} idle_ms={} idle_accept_returns={} process_cpu_us={}",
            elapsed.as_millis(),
            returns() - start_count,
            cpu.as_micros()
        );
        if count > 0 {
            let mut delays = Vec::new();
            for i in 0..64 {
                let start = Instant::now();
                get(&servers[i % count]);
                delays.push(start.elapsed().as_micros());
            }
            delays.sort_unstable();
            println!(
                "E01 servers={count} round_robin_GET_4096_us p50={} p95={} p99={}",
                delays[31], delays[60], delays[63]
            );
        }
        let start = Instant::now();
        drop(servers);
        println!(
            "E01 servers={count} drop_us={}",
            start.elapsed().as_micros()
        );
    }
    let server = root.start();
    let _held = hold_request(&server);
    let start = Instant::now();
    get(&server);
    let delay = start.elapsed();
    let start = Instant::now();
    drop(server);
    println!(
        "E01 partial_header GET_us={} drop_us={}",
        delay.as_micros(),
        start.elapsed().as_micros()
    );
}

#[test]
fn client_disconnects_are_not_fatal_listener_errors() {
    use std::io::{Error, ErrorKind};
    for issue in [
        ErrorKind::Interrupted,
        ErrorKind::ConnectionAborted,
        ErrorKind::ConnectionReset,
    ] {
        assert!(retry_accept(&Error::from(issue)), "{issue:?}");
    }
    assert!(!retry_accept(&Error::from(ErrorKind::PermissionDenied)));
}

#[test]
fn cancelled_local_client_does_not_interrupt_the_next_asset() {
    let root = Fixture::new();
    let server = root.start();
    for _ in 0..4 {
        let partial = hold_request(&server);
        partial.shutdown(std::net::Shutdown::Both).unwrap();
        drop(partial);
    }
    get(&server);
}
