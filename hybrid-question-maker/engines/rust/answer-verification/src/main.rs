use std::io::{self, BufRead, Write};

fn main() {
    hqm_verify_rust::mark_started();
    let stdin = io::stdin();
    let mut out = io::stdout().lock();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let (resp, keep) = hqm_verify_rust::handle_line(line);
        if writeln!(out, "{}", resp).is_err() || out.flush().is_err() {
            break;
        }
        if !keep {
            break;
        }
    }
}
