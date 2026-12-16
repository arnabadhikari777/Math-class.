use hqm_verify_rust::handle_line;
use serde_json::{json, Value};

fn req(op: &str) -> String {
    json!({"protocol_version":"2","request_id":"req-0000001","task_id":"task-0000001","operation":op}).to_string()
}
fn code(v: &Value) -> &str {
    v["error"]["code"].as_str().unwrap()
}

#[test]
fn ping_and_health() {
    let (r, keep) = handle_line(&req("system.ping"));
    assert!(keep && r["ok"] == true && r["data"]["pong"] == true && r["request_id"] == "req-0000001");
    let (h, _) = handle_line(&req("system.health"));
    assert_eq!(h["data"]["phase"], 2);
    assert_eq!(h["data"]["details"]["algorithms_implemented"], 3);
}

#[test]
fn invalid_input_is_rejected_with_contract_codes() {
    let (r, _) = handle_line("{nope");
    assert_eq!(code(&r), "invalid_json");
    assert!(r["request_id"].is_null());
    assert_eq!(code(&handle_line("[1]").0), "invalid_request");
    let mut o: Value = serde_json::from_str(&req("system.ping")).unwrap();
    o["extra"] = json!(1);
    assert_eq!(code(&handle_line(&o.to_string()).0), "invalid_request");
    o = serde_json::from_str(&req("system.ping")).unwrap();
    o["protocol_version"] = json!("1");
    assert_eq!(code(&handle_line(&o.to_string()).0), "unsupported_protocol");
    o = serde_json::from_str(&req("system.ping")).unwrap();
    o["params"] = json!([]);
    assert_eq!(code(&handle_line(&o.to_string()).0), "invalid_request");
    o = serde_json::from_str(&req("system.ping")).unwrap();
    o["deadline_ms"] = json!(true);
    assert_eq!(code(&handle_line(&o.to_string()).0), "invalid_request");
}

#[test]
fn other_operations_are_unsupported() {
    for op in ["verify.answer", "verification.run", "system.reboot", "question.generate"] {
        assert_eq!(code(&handle_line(&req(op)).0), "unsupported_operation");
    }
}

#[test]
fn shutdown_stops() {
    let (r, keep) = handle_line(&req("system.shutdown"));
    assert!(r["ok"] == true && !keep);
}
