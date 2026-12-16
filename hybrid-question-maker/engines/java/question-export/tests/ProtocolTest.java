package hqm.questionexport;

/** Dependency-free tests (run by build.sh): exits non-zero when a check fails. */
public final class ProtocolTest {
    private static int failures = 0;

    private static void check(boolean cond, String what) {
        if (!cond) { failures++; System.err.println("FAIL " + what); }
    }

    private static String req(String op, String extra) {
        return "{\"protocol_version\":\"2\",\"request_id\":\"req-0000001\",\"task_id\":\"task-0000001\",\"operation\":\"" + op + "\"" + extra + "}";
    }

    private static boolean has(String s, String part) { return s.contains(part); }

    public static void main(String[] args) {
        Protocol.Reply r = Protocol.handleLine(req("system.ping", ""));
        check(r.keepRunning() && has(r.line(), "\"pong\":true") && has(r.line(), "\"request_id\":\"req-0000001\""), "ping");
        check(has(Protocol.handleLine(req("system.health", "")).line(), "\"export_formats_implemented\":0"), "health");

        String bad = Protocol.handleLine("{nope").line();
        check(has(bad, "\"invalid_json\"") && has(bad, "\"request_id\":null"), "invalid json");
        check(has(Protocol.handleLine("[1]").line(), "\"invalid_request\""), "array");
        check(has(Protocol.handleLine("{\"a\":1} x").line(), "\"invalid_json\""), "trailing data");
        check(has(Protocol.handleLine(req("system.ping", ",\"extra\":1")).line(), "\"invalid_request\""), "extra field");
        check(has(Protocol.handleLine("{\"protocol_version\":\"1\",\"request_id\":\"req-0000001\"}").line(), "\"unsupported_protocol\""), "protocol 1");
        check(has(Protocol.handleLine(req("system.ping", ",\"params\":[]")).line(), "\"invalid_request\""), "params array");
        check(has(Protocol.handleLine(req("system.ping", ",\"deadline_ms\":true")).line(), "\"invalid_request\""), "deadline bool");
        check(has(Protocol.handleLine(req("system.ping", ",\"deadline_ms\":0")).line(), "\"invalid_request\""), "deadline 0");
        check(has(Protocol.handleLine(req("system.ping", ",\"deadline_ms\":5000")).line(), "\"ok\":true"), "deadline ok");
        for (String op : new String[] {"export.questions", "format.pdf", "system.reboot"}) {
            check(has(Protocol.handleLine(req(op, "")).line(), "\"unsupported_operation\""), "unsupported " + op);
        }
        Protocol.Reply sd = Protocol.handleLine(req("system.shutdown", ""));
        check(!sd.keepRunning() && has(sd.line(), "\"stopping\":true"), "shutdown");

        if (failures > 0) { System.err.println(failures + " check(s) failed"); System.exit(1); }
        System.out.println("all Java protocol checks passed");
    }
}
