//! Deterministic answer verification (operation `answer.verify`).
//!
//! The engine NEVER trusts the AI's choice of option. It re-derives the answer itself with exact, reproducible methods:
//!
//! * `text_arithmetic`    - the question itself is a plain calculation ("What is 12 x 7?"): the engine evaluates the
//!                          arithmetic written IN THE QUESTION and compares it with the options.
//! * `arithmetic_value`   - the question carries a machine-checkable expression (`check.kind = "value"`): evaluated here and
//!                          compared with every option.
//! * `equation_substitution` - `check.kind = "equation"`: every numeric option is substituted into the equation; exactly one
//!                          option must satisfy it.
//!
//! Anything else (history, science facts, language, word problems without a check ...) is answered honestly with
//! `not_checkable`: a generic string comparison cannot establish such answers and the engine does not pretend it can.
//!
//! This is an INDEPENDENT implementation (f64 + recursive descent). The C++ engine implements the same documented grammar
//! separately (long double + precedence climbing); both are tested against `shared/contracts/verification-vectors.json`.

use serde_json::{json, Value};

const MAX_ABS: f64 = 1e15;
const ABS_TOL: f64 = 1e-9; // two values are "equal" when they differ by at most this (small numbers) ...
const REL_TOL: f64 = 1e-13; // ... or by this fraction of their size (large numbers; f64 keeps ~15 digits)

// ------------------------------------------------------------------------------------------------ normalisation

/// Unicode operators -> ASCII; "12 x 7" (x between two numbers) -> "12 * 7".
pub fn normalize(s: &str) -> String {
    let mut t = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '\u{00d7}' | '\u{22c5}' | '\u{00b7}' => t.push('*'),
            '\u{00f7}' => t.push('/'),
            '\u{2212}' | '\u{2013}' | '\u{2014}' => t.push('-'),
            '\u{00b2}' => t.push_str("^2"),
            '\u{00b3}' => t.push_str("^3"),
            '\u{00a0}' => t.push(' '),
            _ => t.push(c),
        }
    }
    // a letter x / X sitting between two numbers is multiplication
    let ch: Vec<char> = t.chars().collect();
    let mut out = String::with_capacity(ch.len());
    for i in 0..ch.len() {
        if (ch[i] == 'x' || ch[i] == 'X') && i > 0 && i + 1 < ch.len() {
            let mut a = i;
            while a > 0 && ch[a - 1] == ' ' {
                a -= 1;
            }
            let mut b = i + 1;
            while b < ch.len() && ch[b] == ' ' {
                b += 1;
            }
            if a > 0 && b < ch.len() && (ch[a - 1].is_ascii_digit() || ch[a - 1] == ')') && (ch[b].is_ascii_digit() || ch[b] == '(') && (a < i || b > i + 1) {
                out.push('*');
                continue;
            }
        }
        out.push(ch[i]);
    }
    out
}

// ------------------------------------------------------------------------------------------------ tokens and parser

#[derive(Debug, Clone, PartialEq)]
enum Tok {
    Num(f64),
    Op(char),
    LP,
    RP,
    Id(String),
}

fn tokenize(s: &str) -> Result<Vec<Tok>, String> {
    let c: Vec<char> = s.chars().collect();
    let mut i = 0;
    let mut out = Vec::new();
    while i < c.len() {
        let ch = c[i];
        if ch == ' ' || ch == '\t' {
            i += 1;
        } else if ch.is_ascii_digit() {
            let st = i;
            while i < c.len() && c[i].is_ascii_digit() {
                i += 1;
            }
            if i < c.len() && c[i] == '.' {
                i += 1;
                if i >= c.len() || !c[i].is_ascii_digit() {
                    return Err("malformed number".into());
                }
                while i < c.len() && c[i].is_ascii_digit() {
                    i += 1;
                }
            }
            let t: String = c[st..i].iter().collect();
            out.push(Tok::Num(t.parse::<f64>().map_err(|_| "malformed number".to_string())?));
            if i < c.len() && (c[i].is_ascii_alphabetic() || c[i] == '.') {
                return Err("implicit multiplication is not supported (write 2*x)".into());
            }
        } else if "+-*/^".contains(ch) {
            out.push(Tok::Op(ch));
            i += 1;
        } else if ch == '(' {
            out.push(Tok::LP);
            i += 1;
        } else if ch == ')' {
            out.push(Tok::RP);
            i += 1;
        } else if ch.is_ascii_alphabetic() {
            let st = i;
            while i < c.len() && c[i].is_ascii_alphabetic() {
                i += 1;
            }
            out.push(Tok::Id(c[st..i].iter().collect::<String>().to_lowercase()));
        } else {
            return Err(format!("unsupported character '{}'", ch));
        }
    }
    Ok(out)
}

struct Parser {
    t: Vec<Tok>,
    p: usize,
    var: Option<(String, f64)>,
    used_var: bool,
    operators: usize,
    depth: usize,
}

type R = Result<f64, String>;

fn guard(v: f64) -> R {
    if !v.is_finite() {
        Err("the value is not a finite number".into())
    } else if v.abs() > MAX_ABS {
        Err("the number is too large".into())
    } else {
        Ok(v)
    }
}

impl Parser {
    fn peek(&self) -> Option<&Tok> {
        self.t.get(self.p)
    }
    fn expr(&mut self) -> R {
        self.depth += 1;
        if self.depth > 100 {
            return Err("the expression is nested too deeply".into());
        }
        let r = self.expr_inner();
        self.depth -= 1;
        r
    }
    fn expr_inner(&mut self) -> R {
        let mut v = self.term()?;
        while let Some(Tok::Op(o)) = self.peek().cloned() {
            if o != '+' && o != '-' {
                break;
            }
            self.p += 1;
            self.operators += 1;
            let r = self.term()?;
            v = guard(if o == '+' { v + r } else { v - r })?;
        }
        Ok(v)
    }
    fn term(&mut self) -> R {
        let mut v = self.unary()?;
        while let Some(Tok::Op(o)) = self.peek().cloned() {
            if o != '*' && o != '/' {
                break;
            }
            self.p += 1;
            self.operators += 1;
            let r = self.unary()?;
            if o == '/' {
                if r == 0.0 {
                    return Err("division by zero".into());
                }
                v = guard(v / r)?;
            } else {
                v = guard(v * r)?;
            }
        }
        Ok(v)
    }
    fn unary(&mut self) -> R {
        self.depth += 1;
        if self.depth > 100 {
            return Err("the expression is nested too deeply".into());
        }
        let r = self.unary_inner();
        self.depth -= 1;
        r
    }
    fn unary_inner(&mut self) -> R {
        match self.peek() {
            Some(Tok::Op('-')) => {
                self.p += 1;
                self.operators += 1;
                Ok(-self.unary()?)
            }
            Some(Tok::Op('+')) => {
                self.p += 1;
                self.unary()
            }
            _ => self.power(),
        }
    }
    fn power(&mut self) -> R {
        let base = self.atom()?;
        if let Some(Tok::Op('^')) = self.peek() {
            self.p += 1;
            self.operators += 1;
            let e = self.unary()?; // right associative, and 2^-1 is allowed
            let r = base.powf(e);
            return guard(r);
        }
        Ok(base)
    }
    fn atom(&mut self) -> R {
        match self.t.get(self.p).cloned() {
            Some(Tok::Num(n)) => {
                self.p += 1;
                Ok(n)
            }
            Some(Tok::LP) => {
                self.p += 1;
                let v = self.expr()?;
                match self.peek() {
                    Some(Tok::RP) => {
                        self.p += 1;
                        Ok(v)
                    }
                    _ => Err("missing )".into()),
                }
            }
            Some(Tok::Id(id)) => {
                self.p += 1;
                if id == "pi" {
                    return Ok(std::f64::consts::PI);
                }
                if id == "sqrt" || id == "abs" {
                    if self.peek() != Some(&Tok::LP) {
                        return Err(format!("{} needs ( )", id));
                    }
                    self.p += 1;
                    let v = self.expr()?;
                    if self.peek() != Some(&Tok::RP) {
                        return Err("missing )".into());
                    }
                    self.p += 1;
                    self.operators += 1;
                    return if id == "abs" {
                        Ok(v.abs())
                    } else if v < 0.0 {
                        Err("square root of a negative number".into())
                    } else {
                        guard(v.sqrt())
                    };
                }
                if let Some((name, val)) = &self.var {
                    if *name == id {
                        self.used_var = true;
                        return Ok(*val);
                    }
                }
                Err(format!("unknown name '{}'", id))
            }
            _ => Err("unexpected end or symbol".into()),
        }
    }
}

/// Evaluates an expression. `var` binds one single-letter variable. Returns (value, operator_count, used_variable).
fn eval(src: &str, var: Option<(&str, f64)>) -> Result<(f64, usize, bool), String> {
    let toks = tokenize(&normalize(src))?;
    if toks.is_empty() {
        return Err("empty expression".into());
    }
    let mut p = Parser { t: toks, p: 0, var: var.map(|(n, v)| (n.to_string(), v)), used_var: false, operators: 0, depth: 0 };
    let v = p.expr()?;
    if p.p != p.t.len() {
        return Err("unexpected text after the expression".into());
    }
    Ok((guard(v)?, p.operators, p.used_var))
}

// ------------------------------------------------------------------------------------------------ options

/// -> (value, unit) of an option written as a number with an optional unit ("36 cm", "20%", "\u20b930", "3/4").
fn option_value(text: &str) -> Result<(f64, String), String> {
    let mut s = normalize(text.trim());
    for p in ['\u{20b9}', '$'] {
        if let Some(r) = s.strip_prefix(p) {
            s = r.trim().to_string();
        }
    }
    let ch: Vec<char> = s.chars().collect();
    let end = ch.iter().rposition(|c| c.is_ascii_digit() || *c == '.' || *c == ')').map(|i| i + 1).unwrap_or(0);
    let (expr, unit) = if end == 0 { (s.clone(), String::new()) } else { (ch[..end].iter().collect::<String>(), ch[end..].iter().collect::<String>().trim().to_string()) };
    let (v, _, used) = eval(&expr, None).map_err(|e| format!("not a plain number ({})", e))?;
    if used {
        return Err("not a plain number".into());
    }
    if unit.chars().any(|c| c.is_ascii_digit() || "+-*/^()=".contains(c)) {
        return Err("not a plain number".into());
    }
    Ok((v, unit))
}

fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= ABS_TOL.max(REL_TOL * a.abs().max(b.abs()))
}

/// Display form of a result: an integer when the value is one (within the tolerance), otherwise 12 significant digits, no exponent,
/// trailing zeros removed. (The C++ engine formats identically; 12 digits are stable across f64 and long double.)
fn fmt_num(v: f64) -> String {
    let a = v.abs();
    if (v - v.round()).abs() <= ABS_TOL.max(REL_TOL * a) {
        return format!("{}", v.round() as i64);
    }
    let decimals = if a >= 1e-4 { (11 - a.log10().floor() as i32).max(0) as usize } else { 10 };
    let s = format!("{:.*}", decimals, v);
    let s = if s.contains('.') { s.trim_end_matches('0').trim_end_matches('.').to_string() } else { s };
    if s == "-0" { "0".into() } else { s }
}

// ------------------------------------------------------------------------------------------------ text arithmetic

const LEADS: [&str; 9] = ["what is the value of", "find the value of", "how much is", "what is", "evaluate", "calculate", "simplify", "compute", "find"];

/// The arithmetic written in a question that is nothing but a calculation, e.g. "What is 12 x 7?" -> "12 * 7".
pub fn text_expression(question: &str) -> Option<String> {
    let t = normalize(question.trim()).to_lowercase();
    for lead in LEADS {
        if let Some(rest) = t.strip_prefix(lead) {
            if !(rest.is_empty() || rest.starts_with(' ') || rest.starts_with(':')) {
                continue;
            }
            let rest = rest.trim_start_matches(':').trim();
            let rest = rest.trim_end_matches(|c: char| c == '?' || c == '.' || c == '=' || c == ' ').trim();
            if rest.is_empty() {
                return None;
            }
            return match eval_syntax(rest) {
                Some(ops) if ops >= 1 => Some(rest.to_string()),
                _ => None,
            };
        }
    }
    None
}

/// Some(operator_count) when `s` is a syntactically valid constant expression (evaluation errors do not matter here).
fn eval_syntax(s: &str) -> Option<usize> {
    let toks = tokenize(&normalize(s)).ok()?;
    if toks.is_empty() || toks.iter().any(|t| matches!(t, Tok::Id(i) if i != "pi" && i != "sqrt" && i != "abs")) {
        return None;
    }
    let mut p = Parser { t: toks, p: 0, var: None, used_var: false, operators: 0, depth: 0 };
    match p.expr() {
        Ok(_) => (p.p == p.t.len()).then_some(p.operators),
        Err(e) if e == "division by zero" || e == "the expression is nested too deeply" || e == "the number is too large" || e == "the value is not a finite number" || e == "square root of a negative number" => Some(1),
        Err(_) => None,
    }
}

fn numbers_in(text: &str) -> Vec<f64> {
    let c: Vec<char> = normalize(text).chars().collect();
    let mut out = vec![];
    let mut i = 0;
    while i < c.len() {
        if c[i].is_ascii_digit() {
            let st = i;
            while i < c.len() && c[i].is_ascii_digit() {
                i += 1;
            }
            if i + 1 < c.len() && c[i] == '.' && c[i + 1].is_ascii_digit() {
                i += 1;
                while i < c.len() && c[i].is_ascii_digit() {
                    i += 1;
                }
            }
            if let Ok(v) = c[st..i].iter().collect::<String>().parse::<f64>() {
                out.push(v);
            }
        } else {
            i += 1;
        }
    }
    out
}

/// Fraction of the distinct numeric literals of `expr` that also appear in the question text (a sanity check that the check
/// belongs to THIS question; it is not proof).
fn grounding(expr: &str, question: &str) -> Option<f64> {
    let toks = tokenize(&normalize(expr)).ok()?;
    let mut lits: Vec<f64> = vec![];
    for t in toks {
        if let Tok::Num(n) = t {
            if !lits.iter().any(|x| *x == n) {
                lits.push(n);
            }
        }
    }
    if lits.is_empty() {
        return None;
    }
    let nums = numbers_in(question);
    let found = lits.iter().filter(|l| nums.iter().any(|n| n == *l)).count();
    Some(found as f64 / lits.len() as f64)
}

// ------------------------------------------------------------------------------------------------ the operation

struct Outcome {
    verdict: &'static str,
    method: &'static str,
    computed: Option<String>,
    matching: Vec<String>,
    evidence: Vec<String>,
}

fn out(verdict: &'static str, method: &'static str, computed: Option<String>, matching: Vec<String>, evidence: Vec<String>) -> Outcome {
    Outcome { verdict, method, computed, matching, evidence }
}

fn not_checkable(why: &str) -> Outcome {
    out("not_checkable", "none", None, vec![], vec![why.to_string()])
}

const LETTERS: [&str; 4] = ["A", "B", "C", "D"];

fn run(p: &Value) -> Result<Outcome, String> {
    let q = p.get("question_text").and_then(|v| v.as_str()).ok_or("question_text is required")?;
    let opts = p.get("options").and_then(|v| v.as_object()).ok_or("options are required")?;
    let proposed = p.get("proposed_answer").and_then(|v| v.as_str()).ok_or("proposed_answer is required")?;
    if !LETTERS.contains(&proposed) {
        return Err("proposed_answer must be A, B, C or D".into());
    }
    let mut texts: Vec<String> = vec![];
    for l in LETTERS {
        texts.push(opts.get(l).and_then(|v| v.as_str()).ok_or("each of the options A-D is required")?.to_string());
    }
    // structure: four non-empty, different options
    let norm: Vec<String> = texts.iter().map(|t| t.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase()).collect();
    if norm.iter().any(|t| t.is_empty()) {
        return Ok(out("contradicted", "none", None, vec![], vec!["an option is empty".into()]));
    }
    for i in 0..4 {
        for j in i + 1..4 {
            if norm[i] == norm[j] {
                return Ok(out("contradicted", "none", None, vec![], vec![format!("options {} and {} are identical", LETTERS[i], LETTERS[j])]));
            }
        }
    }
    // choose the method
    let check = p.get("check").filter(|c| !c.is_null());
    if let Some(expr) = text_expression(q) {
        return Ok(value_outcome(&expr, &texts, proposed, "text_arithmetic", None));
    }
    let Some(check) = check else { return Ok(not_checkable("the question is not a plain calculation and no machine-checkable relation was supplied")) };
    match check.get("kind").and_then(|v| v.as_str()) {
        Some("value") => {
            let expr = check.get("expression").and_then(|v| v.as_str()).ok_or("check.expression is required")?;
            Ok(value_outcome(expr, &texts, proposed, "arithmetic_value", Some(q)))
        }
        Some("equation") => {
            let eq = check.get("equation").and_then(|v| v.as_str()).ok_or("check.equation is required")?;
            let var = check.get("variable").and_then(|v| v.as_str()).unwrap_or("x");
            Ok(equation_outcome(eq, var, &texts, proposed, q))
        }
        _ => Ok(not_checkable("unknown check kind")),
    }
}

fn option_values(texts: &[String]) -> Result<Vec<f64>, String> {
    let mut vals = vec![];
    let mut unit: Option<String> = None;
    for (i, t) in texts.iter().enumerate() {
        let (v, u) = option_value(t).map_err(|e| format!("option {}: {}", LETTERS[i], e))?;
        match &unit {
            None => unit = Some(u),
            Some(first) if *first != u => return Err("the options use different units".into()),
            _ => {}
        }
        vals.push(v);
    }
    Ok(vals)
}

fn value_outcome(expr: &str, texts: &[String], proposed: &str, method: &'static str, ground_in: Option<&str>) -> Outcome {
    if let Some(q) = ground_in {
        match grounding(expr, q) {
            Some(g) if g >= 0.5 => {}
            _ => return not_checkable("the check uses numbers that do not appear in the question, so it cannot be tied to this question"),
        }
    }
    let (v, _, used) = match eval(expr, None) {
        Ok(r) => r,
        Err(e) => return not_checkable(&format!("the expression cannot be evaluated: {}", e)),
    };
    if used {
        return not_checkable("the expression contains a variable");
    }
    let vals = match option_values(texts) {
        Ok(v) => v,
        Err(e) => return not_checkable(&e),
    };
    let matching: Vec<String> = (0..4).filter(|i| close(vals[*i], v)).map(|i| LETTERS[i].to_string()).collect();
    let mut evidence = vec![format!("{} = {}", expr.trim(), fmt_num(v))];
    for i in 0..4 {
        evidence.push(format!("option {} = {}", LETTERS[i], fmt_num(vals[i])));
    }
    let verdict = if matching.len() == 1 && matching[0] == proposed { "confirmed" } else { "contradicted" };
    if matching.is_empty() {
        evidence.push("no option equals the computed value".into());
    } else if matching.len() > 1 {
        evidence.push("more than one option has the computed value".into());
    }
    out(verdict, method, Some(fmt_num(v)), matching, evidence)
}

fn equation_outcome(eq: &str, var: &str, texts: &[String], proposed: &str, question: &str) -> Outcome {
    if var.chars().count() != 1 || !var.chars().all(|c| c.is_ascii_lowercase()) {
        return not_checkable("invalid variable");
    }
    let Some((l, r)) = eq.split_once('=') else { return not_checkable("an equation needs exactly one =") };
    if r.contains('=') {
        return not_checkable("an equation needs exactly one =");
    }
    match grounding(&format!("{}+{}", l, r), question) {
        Some(g) if g >= 0.5 => {}
        _ => return not_checkable("the equation uses numbers that do not appear in the question, so it cannot be tied to this question"),
    }
    let vals = match option_values(texts) {
        Ok(v) => v,
        Err(e) => return not_checkable(&e),
    };
    let mut matching = vec![];
    let mut evidence = vec![format!("equation {} in {}", eq.trim(), var)];
    let mut used_any = false;
    for i in 0..4 {
        let a = eval(l, Some((var, vals[i])));
        let b = eval(r, Some((var, vals[i])));
        match (a, b) {
            (Ok((x, _, u1)), Ok((y, _, u2))) => {
                used_any |= u1 || u2;
                let sat = close(x, y);
                evidence.push(format!("{} = {}: left {} right {}", var, fmt_num(vals[i]), fmt_num(x), fmt_num(y)));
                if sat {
                    matching.push(LETTERS[i].to_string());
                }
            }
            (Err(e), _) | (_, Err(e)) => return not_checkable(&format!("the equation cannot be evaluated: {}", e)),
        }
    }
    if !used_any {
        return not_checkable("the equation does not contain the variable");
    }
    let verdict = if matching.len() == 1 && matching[0] == proposed { "confirmed" } else { "contradicted" };
    if matching.is_empty() {
        evidence.push("no option satisfies the equation".into());
    } else if matching.len() > 1 {
        evidence.push("more than one option satisfies the equation".into());
    }
    out(verdict, "equation_substitution", None, matching, evidence)
}

/// Handles `answer.verify`. Err = a malformed request (reported as invalid_request).
pub fn verify(params: &Value) -> Result<Value, String> {
    if params.get("contract").and_then(|v| v.as_str()) != Some("answer-verify/1") {
        return Err("params do not follow the answer-verify/1 contract".into());
    }
    let o = run(params)?;
    let mut v = json!({"verdict": o.verdict, "method": o.method, "matching_options": o.matching, "evidence": o.evidence});
    if let Some(c) = o.computed {
        v["computed"] = json!(c);
    }
    Ok(v)
}
