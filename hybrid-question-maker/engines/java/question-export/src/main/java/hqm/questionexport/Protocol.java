package hqm.questionexport;

import java.util.Map;
import java.util.Set;

/**
 * Protocol v2 for the Java question-export engine (JSON Lines over stdin/stdout).
 * The engine never speaks first and never works on its own: every action answers a request line sent by the Go
 * orchestrator. It cannot contact another engine. Phase 1 contains NO export or formatting logic.
 */
final class Protocol {
    static final String NAME = "question-export";
    static final String VERSION = "0.1.0";
    static final String LANGUAGE = "java";
    private static final long STARTED = System.nanoTime();
    private static final Set<String> KEYS = Set.of("protocol_version", "request_id", "task_id", "operation", "params", "deadline_ms");

    /** Response line plus whether the process keeps running. */
    record Reply(String line, boolean keepRunning) {}

    private record Err(String code, String message) {}

    private static boolean validId(Object o) {
        if (!(o instanceof String s) || s.length() < 8 || s.length() > 64) return false;
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-')) return false;
        }
        return true;
    }

    private static boolean validOperation(Object o) {
        if (!(o instanceof String s) || s.length() > 80) return false;
        String[] parts = s.split("\\.", -1);
        if (parts.length < 2) return false;
        for (String p : parts) {
            if (p.isEmpty() || p.charAt(0) < 'a' || p.charAt(0) > 'z') return false;
            for (int i = 0; i < p.length(); i++) {
                char c = p.charAt(i);
                if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_')) return false;
            }
        }
        return true;
    }

    private static String response(String rid, String data, Err e) {
        StringBuilder o = new StringBuilder("{\"protocol_version\":\"2\",\"request_id\":");
        o.append(rid == null ? "null" : Json.quote(rid));
        o.append(",\"engine\":{\"name\":\"").append(NAME).append("\",\"version\":\"").append(VERSION).append("\",\"language\":\"").append(LANGUAGE).append("\"}");
        if (e == null) {
            o.append(",\"ok\":true,\"status\":\"succeeded\",\"data\":").append(data).append(",\"error\":null}");
        } else {
            o.append(",\"ok\":false,\"status\":\"failed\",\"data\":null,\"error\":{\"code\":").append(Json.quote(e.code))
                    .append(",\"message\":").append(Json.quote(e.message)).append(",\"retryable\":false}}");
        }
        return o.toString();
    }

    static Reply handleLine(String line) {
        Object parsed;
        try {
            parsed = Json.parse(line);
        } catch (Json.ParseException ex) {
            return new Reply(response(null, null, new Err("invalid_json", "Request line is not valid JSON")), true);
        }
        if (!(parsed instanceof Map<?, ?> req)) {
            return new Reply(response(null, null, new Err("invalid_request", "Request must be a JSON object")), true);
        }
        String rid = validId(req.get("request_id")) ? (String) req.get("request_id") : null;
        Err bad = validate(req);
        if (bad != null) return new Reply(response(rid, null, bad), true);

        String op = (String) req.get("operation");
        switch (op) {
            case "system.ping":
                return new Reply(response(rid, "{\"pong\":true}", null), true);
            case "system.health": {
                long up = (System.nanoTime() - STARTED) / 1_000_000L;
                String d = "{\"state\":\"ready\",\"uptime_ms\":" + up + ",\"phase\":1,\"details\":{\"role\":\"question-data formatting and export utilities\",\"export_formats_implemented\":0}}";
                return new Reply(response(rid, d, null), true);
            }
            case "system.describe": {
                String d = "{\"name\":\"" + NAME + "\",\"version\":\"" + VERSION + "\",\"language\":\"" + LANGUAGE + "\",\"kind\":\"utility\",\"phase\":1,"
                        + "\"operations\":[\"system.ping\",\"system.health\",\"system.describe\",\"system.shutdown\"],"
                        + "\"notes\":\"Phase 1: no export or formatting logic is implemented.\"}";
                return new Reply(response(rid, d, null), true);
            }
            case "system.shutdown":
                return new Reply(response(rid, "{\"stopping\":true}", null), false);
            default:
                return new Reply(response(rid, null, new Err("unsupported_operation", "Operation is not supported by this engine in Phase 1")), true);
        }
    }

    private static Err validate(Map<?, ?> req) {
        Object pv = req.get("protocol_version");
        if (!(pv instanceof String p)) return new Err("invalid_request", "protocol_version is required");
        if (!p.equals("2")) return new Err("unsupported_protocol", "Only protocol_version 2 is supported");
        for (Object k : req.keySet()) {
            if (!KEYS.contains(k)) return new Err("invalid_request", "Unknown field in request");
        }
        if (!validId(req.get("request_id")) || !validId(req.get("task_id"))) return new Err("invalid_request", "request_id/task_id is missing or invalid");
        if (!validOperation(req.get("operation"))) return new Err("invalid_request", "operation is missing or invalid");
        if (req.containsKey("params") && !(req.get("params") instanceof Map)) return new Err("invalid_request", "params must be an object");
        if (req.containsKey("deadline_ms")) {
            Object d = req.get("deadline_ms");
            boolean ok = false;
            if (d instanceof Json.Num n && n.isInteger() && n.raw().length() <= 7) {
                long v = Long.parseLong(n.raw());
                ok = v >= 1 && v <= 600000;
            }
            if (!ok) return new Err("invalid_request", "deadline_ms must be an integer between 1 and 600000");
        }
        return null;
    }
}
