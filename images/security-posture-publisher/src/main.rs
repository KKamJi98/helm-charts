use std::env;
use std::process::ExitCode;

use chrono::Utc;
use security_posture_publisher::{
    PublisherConfig, build_http_client, collect_snapshot, publish_snapshot, run_self_test,
};

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("--version" | "-V") => {
            println!("security-posture-publisher {}", env!("CARGO_PKG_VERSION"));
            ExitCode::SUCCESS
        }
        Some("--self-test") => match run_self_test() {
            Ok(summary) => {
                println!("{summary}");
                ExitCode::SUCCESS
            }
            Err(err) => {
                eprintln!("self-test failed: {err}");
                ExitCode::FAILURE
            }
        },
        Some("--dry-run") => run(true),
        None => run(false),
        Some(other) => {
            eprintln!("unsupported argument: {other}");
            ExitCode::FAILURE
        }
    }
}

fn run(dry_run: bool) -> ExitCode {
    let config = match PublisherConfig::from_env() {
        Ok(c) => c,
        Err(err) => {
            eprintln!("config error: {err}");
            return ExitCode::FAILURE;
        }
    };
    let client = match build_http_client(config.timeout) {
        Ok(c) => c,
        Err(err) => {
            eprintln!("http client error: {err}");
            return ExitCode::FAILURE;
        }
    };
    let snapshot = match collect_snapshot(&client, &config, Utc::now()) {
        Ok(s) => s,
        Err(err) => {
            eprintln!("collect error: {err}");
            return ExitCode::FAILURE;
        }
    };
    if dry_run {
        match serde_json::to_string_pretty(&snapshot) {
            Ok(json) => {
                println!("{json}");
                return ExitCode::SUCCESS;
            }
            Err(err) => {
                eprintln!("serialize error: {err}");
                return ExitCode::FAILURE;
            }
        }
    }
    if let Err(err) = publish_snapshot(&client, &config, &snapshot) {
        eprintln!("publish error: {err}");
        return ExitCode::FAILURE;
    }
    let dt_status = snapshot
        .dependency_track
        .as_ref()
        .map(|dt| dt.status.as_str());
    println!(
        "{}",
        serde_json::json!({
            "accepted": true,
            "schemaVersion": snapshot.schema_version,
            "clusterId": snapshot.cluster_id,
            "sbomStatus": snapshot.sbom.status,
            "dependencyTrackStatus": dt_status,
            "runtimeStatus": snapshot.runtime.status,
        })
    );
    ExitCode::SUCCESS
}
