use chrono::Utc;
use futures_util::StreamExt;
use regex::RegexSet;
use reqwest::Client;
use serde::Serialize;
use std::collections::VecDeque;
use std::env;
use tracing::{error, info, warn};
use bytes::BytesMut;

const LOG_BUFFER_SIZE: usize = 50;

#[derive(Debug, Serialize)]
struct PostMortemReport {
    container_id: String,
    error_type: String,
    log_tail: Vec<String>,
}

const PATTERN_NAMES: &[&str] = &[
    "panic",
    "goroutine_dump",
    "runtime_error",
    "python_traceback",
    "raise_error",
    "syntax_error",
    "http_500",
    "error_500",
    "http_5xx",
    "SIGSEGV",
    "SIGABRT",
    "OOMKilled",
    "out_of_memory",
    "segfault",
    "ReferenceError",
    "TypeError",
    "unhandled_rejection",
    "java_thread_exception",
    "java_exception",
    "FATAL",
    "killed",
];

fn build_crash_patterns() -> RegexSet {
    let patterns: Vec<&str> = vec![
        r#"(?i)panic:"#,
        r#"(?i)goroutine \d+ \["#,
        r#"(?i)runtime error:"#,
        r#"Traceback \(most recent call last\)"#,
        r#"(?i)raise \w+Error"#,
        r#"(?i)SyntaxError:"#,
        r#"(?i)\b500\b.*internal server error"#,
        r#"(?i)Error 500"#,
        r#"HTTP/\d\.\d"\s+5\d\d"#,
        r#"(?i)SIGSEGV"#,
        r#"(?i)SIGABRT"#,
        r#"(?i)OOMKilled"#,
        r#"(?i)out of memory"#,
        r#"(?i)segmentation fault"#,
        r#"(?i)ReferenceError:"#,
        r#"(?i)TypeError:"#,
        r#"(?i)unhandled.*rejection"#,
        r#"(?i)Exception in thread"#,
        r#"(?i)java\.lang\.\w+Exception"#,
        r#"(?i)FATAL"#,
        r#"(?i)killed"#,
    ];
    RegexSet::new(patterns).expect("invalid regex patterns")
}

fn classify_severity(match_indices: &[usize]) -> &'static str {
    for idx in match_indices {
        match idx {
            0..=2 => return "CRITICAL",
            3..=4 => return "CRITICAL",
            5 => return "HIGH",
            6..=8 => return "HIGH",
            9..=13 => return "CRITICAL",
            14..=16 => return "HIGH",
            17..=18 => return "CRITICAL",
            19 => return "CRITICAL",
            20 => return "HIGH",
            _ => {}
        }
    }
    "MEDIUM"
}

fn get_trigger_pattern(match_indices: &[usize]) -> String {
    match_indices
        .first()
        .and_then(|i| PATTERN_NAMES.get(*i))
        .unwrap_or(&"unknown")
        .to_string()
}

async fn run_tripwire(
    go_manager_url: &str,
    orchestrator_url: &str,
    container_id: &str,
) -> Result<(), Box<dyn std::error::Error>> {
    let client = Client::new();
    let patterns = build_crash_patterns();
    let mut log_buffer: VecDeque<String> = VecDeque::with_capacity(LOG_BUFFER_SIZE);

    let logs_url = format!("{}/logs?id={}", go_manager_url, container_id);
    info!("connecting to log stream: {}", logs_url);

    let response = client.get(&logs_url).send().await?;

    if !response.status().is_success() {
        error!("log stream returned {}", response.status());
        return Err(format!("log stream returned {}", response.status()).into());
    }

    info!("log stream connected, scanning for crash signatures");

    let mut stream = response.bytes_stream();
    let mut buffer = BytesMut::with_capacity(8192);
    let mut leftover_header: Option<[u8; 8]> = None;

    while let Some(chunk_result) = stream.next().await {
        let chunk = chunk_result?;
        buffer.extend_from_slice(&chunk);

        loop {
            if leftover_header.is_none() {
                if buffer.len() < 8 {
                    break; // Not enough data for header
                }
                let mut h = [0u8; 8];
                h.copy_from_slice(&buffer.split_to(8));
                leftover_header = Some(h);
            }

            let header = leftover_header.unwrap();
            let payload_len = u32::from_be_bytes([header[4], header[5], header[6], header[7]]) as usize;

            if buffer.len() < payload_len {
                break; // Wait for rest of payload
            }

            let payload = buffer.split_to(payload_len);
            leftover_header = None;

            let log_line = String::from_utf8_lossy(&payload).trim().to_string();
            if log_line.is_empty() {
                continue;
            }

            if log_buffer.len() >= LOG_BUFFER_SIZE {
                log_buffer.pop_front();
            }
            log_buffer.push_back(log_line.clone());

            // Print normal logs for console inspection
            info!("[LOG] {}", log_line);

            let matches: Vec<usize> = patterns.matches(&log_line).into_iter().collect();

            if !matches.is_empty() {
                let severity = classify_severity(&matches);
                let trigger = get_trigger_pattern(&matches);

                warn!(
                    "CRASH DETECTED | trigger={} severity={} line={}",
                    trigger, severity, log_line
                );

                let report = PostMortemReport {
                    container_id: container_id.to_string(),
                    error_type: format!("{} - {}", trigger, log_line),
                    log_tail: log_buffer.iter().cloned().collect(),
                };

                info!("sending post-mortem to orchestrator");
                let webhook_url = format!("{}/orchestrator/post-mortem", orchestrator_url);
                let webhook_result = client
                    .post(&webhook_url)
                    .json(&report)
                    .send()
                    .await;

                match webhook_result {
                    Ok(resp) => info!("post-mortem delivered, status={}", resp.status()),
                    Err(e) => error!("failed to deliver post-mortem: {}", e),
                }

                info!("killing crashed container {}", container_id);
                let kill_url = format!("{}/kill?id={}", go_manager_url, container_id);
                let kill_result = client.get(&kill_url).send().await;

                match kill_result {
                    Ok(resp) => info!("container killed, status={}", resp.status()),
                    Err(e) => error!("kill request failed: {}", e),
                }

                return Ok(());
            }
        }
    }

    info!("log stream ended without crash detection. Treating as premature exit.");
    let report = PostMortemReport {
        container_id: container_id.to_string(),
        error_type: "Premature Exit / Stop".to_string(),
        log_tail: log_buffer.iter().cloned().collect(),
    };

    let webhook_url = format!("{}/orchestrator/post-mortem", orchestrator_url);
    let webhook_result = client
        .post(&webhook_url)
        .json(&report)
        .send()
        .await;

    match webhook_result {
        Ok(resp) => info!("post-mortem delivered on exit, status={}", resp.status()),
        Err(e) => error!("failed to deliver exit post-mortem: {}", e),
    }

    info!("killing container {} on exit", container_id);
    let kill_url = format!("{}/kill?id={}", go_manager_url, container_id);
    let _ = client.get(&kill_url).send().await;

    Ok(())
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_target(false)
        .init();

    // Support both CLI argument and Environment Variable for CONTAINER_ID
    let container_id = std::env::args().nth(1).unwrap_or_else(|| {
        env::var("CONTAINER_ID").unwrap_or_else(|_| {
            eprintln!("ERROR: CONTAINER_ID env var or command line argument required");
            std::process::exit(1);
        })
    });

    let go_manager_url =
        env::var("GO_MANAGER_URL").unwrap_or_else(|_| "http://localhost:8080".to_string());
    let orchestrator_url =
        env::var("ORCHESTRATOR_URL").unwrap_or_else(|_| "http://localhost:9000".to_string());

    info!(
        "synthetica tripwire starting | go={} orchestrator={} container={}",
        go_manager_url, orchestrator_url, container_id
    );

    if let Err(e) = run_tripwire(&go_manager_url, &orchestrator_url, &container_id).await {
        error!("tripwire failed: {}", e);
        std::process::exit(1);
    }
}
