package hqm.questionexport;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Small strict JSON parser (RFC 8259) and string escaper. Standard library only. */
final class Json {
    /** A JSON number kept as its source text, so integers can be told from other numbers. */
    record Num(String raw) {
        boolean isInteger() { return raw.matches("-?(0|[1-9][0-9]*)"); }
    }

    static final class ParseException extends Exception {
        private static final long serialVersionUID = 1L;
        ParseException(String m) { super(m); }
    }

    private final String s;
    private int pos;

    private Json(String s) { this.s = s; }

    /** Parses exactly one JSON value (nothing but whitespace may follow). */
    static Object parse(String text) throws ParseException {
        Json p = new Json(text);
        p.skip();
        Object v = p.value(0);
        p.skip();
        if (p.pos != text.length()) throw new ParseException("trailing data");
        return v;
    }

    private void skip() {
        while (pos < s.length()) {
            char c = s.charAt(pos);
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') pos++; else break;
        }
    }

    private Object value(int depth) throws ParseException {
        if (depth > 64 || pos >= s.length()) throw new ParseException("bad value");
        char c = s.charAt(pos);
        switch (c) {
            case '{': return object(depth);
            case '[': return array(depth);
            case '"': return string();
            case 't': lit("true"); return Boolean.TRUE;
            case 'f': lit("false"); return Boolean.FALSE;
            case 'n': lit("null"); return null;
            default: return number();
        }
    }

    private void lit(String w) throws ParseException {
        if (!s.startsWith(w, pos)) throw new ParseException("bad literal");
        pos += w.length();
    }

    private Map<String, Object> object(int depth) throws ParseException {
        Map<String, Object> m = new LinkedHashMap<>();
        pos++;
        skip();
        if (pos < s.length() && s.charAt(pos) == '}') { pos++; return m; }
        while (true) {
            skip();
            String k = string();
            skip();
            if (pos >= s.length() || s.charAt(pos++) != ':') throw new ParseException("expected ':'");
            skip();
            m.put(k, value(depth + 1));
            skip();
            if (pos >= s.length()) throw new ParseException("unterminated object");
            char c = s.charAt(pos++);
            if (c == ',') continue;
            if (c == '}') return m;
            throw new ParseException("bad object");
        }
    }

    private List<Object> array(int depth) throws ParseException {
        List<Object> l = new ArrayList<>();
        pos++;
        skip();
        if (pos < s.length() && s.charAt(pos) == ']') { pos++; return l; }
        while (true) {
            skip();
            l.add(value(depth + 1));
            skip();
            if (pos >= s.length()) throw new ParseException("unterminated array");
            char c = s.charAt(pos++);
            if (c == ',') continue;
            if (c == ']') return l;
            throw new ParseException("bad array");
        }
    }

    private String string() throws ParseException {
        if (pos >= s.length() || s.charAt(pos) != '"') throw new ParseException("expected string");
        pos++;
        StringBuilder b = new StringBuilder();
        while (pos < s.length()) {
            char c = s.charAt(pos++);
            if (c == '"') return b.toString();
            if (c < 0x20) throw new ParseException("control character in string");
            if (c != '\\') { b.append(c); continue; }
            if (pos >= s.length()) throw new ParseException("bad escape");
            char e = s.charAt(pos++);
            switch (e) {
                case '"': b.append('"'); break;
                case '\\': b.append('\\'); break;
                case '/': b.append('/'); break;
                case 'b': b.append('\b'); break;
                case 'f': b.append('\f'); break;
                case 'n': b.append('\n'); break;
                case 'r': b.append('\r'); break;
                case 't': b.append('\t'); break;
                case 'u':
                    if (pos + 4 > s.length()) throw new ParseException("bad \\u escape");
                    try { b.append((char) Integer.parseInt(s.substring(pos, pos + 4), 16)); }
                    catch (NumberFormatException x) { throw new ParseException("bad \\u escape"); }
                    pos += 4;
                    break;
                default: throw new ParseException("bad escape");
            }
        }
        throw new ParseException("unterminated string");
    }

    private Num number() throws ParseException {
        int start = pos;
        if (pos < s.length() && s.charAt(pos) == '-') pos++;
        if (!digit()) throw new ParseException("bad number");
        if (s.charAt(pos) == '0') pos++; else while (digit()) pos++;
        if (pos < s.length() && s.charAt(pos) == '.') {
            pos++;
            if (!digit()) throw new ParseException("bad number");
            while (digit()) pos++;
        }
        if (pos < s.length() && (s.charAt(pos) == 'e' || s.charAt(pos) == 'E')) {
            pos++;
            if (pos < s.length() && (s.charAt(pos) == '+' || s.charAt(pos) == '-')) pos++;
            if (!digit()) throw new ParseException("bad number");
            while (digit()) pos++;
        }
        return new Num(s.substring(start, pos));
    }

    private boolean digit() { return pos < s.length() && s.charAt(pos) >= '0' && s.charAt(pos) <= '9'; }

    /** JSON string literal with quotes. */
    static String quote(String v) {
        StringBuilder b = new StringBuilder("\"");
        for (int i = 0; i < v.length(); i++) {
            char c = v.charAt(i);
            switch (c) {
                case '"': b.append("\\\""); break;
                case '\\': b.append("\\\\"); break;
                case '\n': b.append("\\n"); break;
                case '\r': b.append("\\r"); break;
                case '\t': b.append("\\t"); break;
                default:
                    if (c < 0x20) b.append(String.format("\\u%04x", (int) c)); else b.append(c);
            }
        }
        return b.append('"').toString();
    }
}
