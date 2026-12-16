//! Runs the shared verification vectors (shared/contracts/verification-vectors.json) through the real protocol entry point.
//! The C++ engine runs the very same file, so both implementations are held to one specification.
use hqm_verify_rust::handle_line;
use serde_json::{json, Value};

fn vectors() -> Vec<Value> {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../shared/contracts/verification-vectors.json");
    let v: Value = serde_json::from_str(&std::fs::read_to_string(path).expect("vectors file")).unwrap();
    v["vectors"].as_array().unwrap().clone()
}

fn verify(params: &Value) -> Value {
    let line = json!({"protocol_version":"2","request_id":"req-0000001","task_id":"task-0000001","operation":"answer.verify","params":params}).to_string();
    handle_line(&line).0
}

#[test]
fn every_shared_vector_gives_the_documented_answer() {
    let vs = vectors();
    assert!(vs.len() >= 25);
    for v in vs {
        let name = v["name"].as_str().unwrap();
        let r = verify(&v["params"]);
        assert_eq!(r["ok"], true, "{name}: {r}");
        let d = &r["data"];
        let e = &v["expect"];
        assert_eq!(d["verdict"], e["verdict"], "{name}: verdict ({d})");
        assert_eq!(d["method"], e["method"], "{name}: method ({d})");
        assert_eq!(d["matching_options"], e["matching_options"], "{name}: matching ({d})");
        if e.get("computed").is_some() {
            assert_eq!(d["computed"], e["computed"], "{name}: computed");
        }
        assert!(d["evidence"].as_array().map(|a| !a.is_empty()).unwrap_or(false), "{name}: evidence must explain the verdict");
    }
}

#[test]
fn a_proposed_answer_is_never_trusted_without_a_method() {
    // the AI's choice of option alone (no calculation, no check) can never be 'confirmed'
    let p = json!({"contract":"answer-verify/1","question_text":"Who wrote the play Hamlet?","options":{"A":"Shakespeare","B":"Marlowe","C":"Jonson","D":"Webster"},"proposed_answer":"A"});
    let r = verify(&p);
    assert_eq!(r["data"]["verdict"], "not_checkable");
    assert_eq!(r["data"]["method"], "none");
}

#[test]
fn malformed_params_are_invalid_requests_not_crashes() {
    for p in [json!({}), json!({"contract":"answer-verify/1"}), json!({"contract":"answer-verify/1","question_text":"q","options":{"A":"1"},"proposed_answer":"A"}),
              json!({"contract":"answer-verify/1","question_text":"q","options":{"A":"1","B":"2","C":"3","D":"4"},"proposed_answer":"Z"})] {
        let r = verify(&p);
        assert_eq!(r["ok"], false);
        assert_eq!(r["error"]["code"], "invalid_request");
    }
    // a request without params at all
    let line = json!({"protocol_version":"2","request_id":"req-0000001","task_id":"task-0000001","operation":"answer.verify"}).to_string();
    assert_eq!(handle_line(&line).0["error"]["code"], "invalid_request");
}

#[test]
fn hostile_expressions_are_refused_quickly() {
    let deep = format!("{}1{}", "(".repeat(5000), ")".repeat(5000));
    let p = json!({"contract":"answer-verify/1","question_text":"What is 1 + 1?","options":{"A":"2","B":"3","C":"4","D":"5"},"proposed_answer":"A","check":{"kind":"value","expression":deep}});
    // the text arithmetic path answers this one, the deep check is never evaluated
    assert_eq!(verify(&p)["data"]["verdict"], "confirmed");
    let w = json!({"contract":"answer-verify/1","question_text":"A box holds 1 item. How many in 1 boxes?","options":{"A":"2","B":"3","C":"4","D":"5"},"proposed_answer":"A","check":{"kind":"value","expression":format!("{}1{}", "(".repeat(5000), ")".repeat(5000))}});
    assert_eq!(verify(&w)["data"]["verdict"], "not_checkable"); // deep nesting: refused, no stack overflow
    let m = json!({"contract":"answer-verify/1","question_text":"A box holds 1 item. How many in 1 boxes?","options":{"A":"2","B":"3","C":"4","D":"5"},"proposed_answer":"A","check":{"kind":"value","expression":"-".repeat(5000)+"1"}});
    assert_eq!(verify(&m)["data"]["verdict"], "not_checkable");
    let q = json!({"contract":"answer-verify/1","question_text":"A box holds 1 item. How many in 1 boxes?","options":{"A":"2","B":"3","C":"4","D":"5"},"proposed_answer":"A","check":{"kind":"value","expression":"9^9^9"}});
    assert_eq!(verify(&q)["data"]["verdict"], "not_checkable");
}
