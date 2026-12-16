package tests

import (
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

// Static safety and architecture checks over the whole hybrid-question-maker tree. They read source files only.

func walk(t *testing.T, root string, skipDirs []string, visit func(path, rel string, content string)) {
	t.Helper()
	err := filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel, _ := filepath.Rel(root, p)
		if d.IsDir() {
			for _, s := range skipDirs {
				if d.Name() == s {
					return filepath.SkipDir
				}
			}
			return nil
		}
		b, rerr := os.ReadFile(p)
		if rerr != nil || len(b) > 2<<20 || strings.ContainsRune(string(b[:min(len(b), 512)]), 0) {
			return nil // unreadable or binary
		}
		visit(p, filepath.ToSlash(rel), string(b))
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

var buildDirs = []string{"target", "build", "node_modules", "dist", ".git", "__pycache__", ".pytest_cache", "gocache", "bin"}

func goProduction(t *testing.T, visit func(rel, content string)) {
	t.Helper()
	root := filepath.Join(repoRoot(), "backend", "go-orchestrator")
	walk(t, root, buildDirs, func(p, rel, c string) {
		if strings.HasSuffix(p, ".go") && !strings.HasSuffix(p, "_test.go") && !strings.HasPrefix(rel, "tests/") {
			visit(rel, c)
		}
	})
}

var lineComment = regexp.MustCompile(`(?m)//.*$`)

func stripGoComments(c string) string { return lineComment.ReplaceAllString(c, "") }

func TestNoDestructiveDatabaseCallsInProductionCode(t *testing.T) {
	banned := regexp.MustCompile(`\.Drop\(|DropDatabase|DropIndex|DropAll|DropOne|\.Indexes\(\)\.Drop|RenameCollection|"\$out"|"\$merge"`)
	deleteMany := regexp.MustCompile(`DeleteMany\(`)
	n := 0
	goProduction(t, func(rel, c string) {
		n++
		c = stripGoComments(c)
		if m := banned.FindString(c); m != "" {
			t.Errorf("%s contains a destructive database call: %s", rel, m)
		}
		ownDeletes := strings.HasPrefix(rel, "internal/questionbank/") || strings.HasPrefix(rel, "internal/genbank/")
		if deleteMany.MatchString(c) && !ownDeletes {
			t.Errorf("%s: DeleteMany is only allowed for the teacher's own question deletion in the question banks", rel)
		}
		if strings.Contains(c, "DeleteMany(") && ownDeletes {
			// every bulk delete must be scoped by owner AND ids
			for _, line := range strings.Split(c, "\n") {
				if strings.Contains(line, "DeleteMany(") && !(strings.Contains(line, "owner") || strings.Contains(line, "filter") || strings.Contains(line, "bson.D")) {
					t.Errorf("%s: unscoped DeleteMany: %s", rel, strings.TrimSpace(line))
				}
			}
		}
	})
	if n < 20 {
		t.Fatalf("only %d production Go files scanned - the scan is not looking in the right place", n)
	}
}

func TestNoCredentialsInTheRepository(t *testing.T) {
	root := repoRoot()
	patterns := map[string]*regexp.Regexp{
		"Google API key":               regexp.MustCompile(`AIza[0-9A-Za-z_\-]{35}`),
		"MongoDB URI with credentials": regexp.MustCompile(`mongodb(\+srv)?://[^:/\s"'<>]+:[^@\s"'<>]{4,}@[a-zA-Z0-9.\-]+`),
		"private key":                  regexp.MustCompile(`-----BEGIN [A-Z ]*PRIVATE KEY-----`),
		"long hex secret":              regexp.MustCompile(`(?i)(secret|password|api[_-]?key)\s*[=:]\s*["']?[0-9a-f]{40,}`),
	}
	placeholder := regexp.MustCompile(`(?i)(example|placeholder|your[-_]|<|user:pass|test|fake|0123456789|xxxx|\.\.\.|\$\{|\bUSERNAME\b|\bPASSWORD\b|TopSecretPw9|hqmuser)`)
	files := 0
	walk(t, root, buildDirs, func(p, rel, c string) {
		files++
		if strings.HasSuffix(rel, "_test.go") || strings.HasPrefix(rel, "backend/go-orchestrator/tests/") {
			return // tests use obviously fake values on purpose
		}
		for name, re := range patterns {
			for _, m := range re.FindAllString(c, -1) {
				if !placeholder.MatchString(m) {
					t.Errorf("%s: looks like a real %s: %.30s...", rel, name, m)
				}
			}
		}
		base := filepath.Base(rel)
		if (base == ".env" || (strings.HasPrefix(base, ".env.") && base != ".env.example")) && !strings.HasSuffix(base, ".example") {
			t.Errorf("%s: an environment file with secrets must never be committed", rel)
		}
	})
	if files < 50 {
		t.Fatalf("only %d files scanned", files)
	}
	gi, err := os.ReadFile(filepath.Join(root, ".gitignore"))
	if err != nil || !strings.Contains(string(gi), ".env") {
		t.Fatal(".gitignore must exclude .env files")
	}
	ex, err := os.ReadFile(filepath.Join(root, ".env.example"))
	if err != nil {
		t.Fatal(err)
	}
	for _, line := range strings.Split(string(ex), "\n") {
		if m := regexp.MustCompile(`^(HYBRID_SECRET_KEY|INTERNAL_API_SECRET|HYBRID_SSO_SECRET|GEMINI_API_KEY[_0-9]*)=(.+)$`).FindStringSubmatch(line); m != nil && !strings.Contains(strings.ToLower(m[2]), "change") && !strings.Contains(m[2], "<") {
			t.Errorf(".env.example must not hold values for %s", m[1])
		}
	}
}

func TestNoObsoleteUploadOrOCRWorkflowRemains(t *testing.T) {
	root := repoRoot()
	for _, gone := range []string{"engines/python/ocr-engine", "engines/python/pdf-engine", "engines/python/ai-engine", "engines/python/mcq-engine", "engines/python/image-engine", "engines/cpp/ocr-engine", "engines/cpp/image-processing", "engines/go", "backend/hqm", "backend/app.py", "frontend/src", "deployment/render.yaml", "deployment/render.flask-legacy.yaml", "engines/c"} {
		if _, err := os.Stat(filepath.Join(root, gone)); err == nil {
			t.Errorf("obsolete path still present: %s", gone)
		}
	}
	upload := regexp.MustCompile(`(?i)type\s*=\s*["']file["']|\bFormData\b|multipart/form-data|ParseMultipartForm|FormFile\(|\.pdf\b.*upload|input\[type=file\]|\bpytesseract\b|\bPyMuPDF\b|\bfitz\b|tesseract|\bocr_engine\b|"/jobs"|/api/v1/jobs`)
	walk(t, root, buildDirs, func(p, rel, c string) {
		if strings.HasSuffix(rel, "_test.go") || strings.HasPrefix(rel, "backend/go-orchestrator/tests/") || strings.HasPrefix(rel, "docs/") || strings.HasPrefix(rel, "tests/") || strings.HasPrefix(rel, "frontend/tests/") || rel == "frontend/scripts/build.mjs" || strings.HasSuffix(rel, ".md") {
			return // the build script and the frontend tests mention these words only to FORBID/assert-absent them
		}
		if m := upload.FindString(c); m != "" {
			t.Errorf("%s still mentions an upload/OCR/job workflow: %q", rel, m)
		}
	})
}

// Phase 2: the ONLY code that may call an AI service is the Python Gemini engine (client.py / generate.py).
func TestExternalAICallsExistOnlyInTheGeminiEngine(t *testing.T) {
	root := repoRoot()
	apiCalls := regexp.MustCompile(`generativelanguage\.googleapis\.com|api\.anthropic\.com|openai\.com|http\.Get\(|http\.Post\(|http\.NewRequest|&http\.Client|http\.DefaultClient|google\.genai|GenerativeModel|generateContent|aiplatform`)
	walk(t, root, buildDirs, func(p, rel, c string) {
		if strings.HasSuffix(rel, "_test.go") || strings.HasPrefix(rel, "backend/go-orchestrator/tests/") || strings.HasSuffix(rel, ".md") || strings.HasPrefix(rel, "tests/") || strings.HasPrefix(rel, "frontend/") || strings.Contains(rel, "/tests/") {
			return
		}
		if strings.HasPrefix(rel, "engines/python/gemini-engine/") {
			return // the Gemini engine is the one place allowed to talk to the AI service
		}
		if m := apiCalls.FindString(c); m != "" {
			t.Errorf("%s makes or references an outbound AI/HTTP call (%q) - only the Python Gemini engine may do that", rel, m)
		}
	})
	// nothing in Go outside tests may import net/http as a client; only the server package uses net/http
	goProduction(t, func(rel, c string) {
		if strings.Contains(c, `"net/http"`) && !strings.HasPrefix(rel, "internal/api/") && !strings.HasPrefix(rel, "internal/security/") && !strings.HasPrefix(rel, "cmd/") {
			t.Errorf("%s imports net/http", rel)
		}
	})
}

// Go is the only orchestrator: no engine may start another process, open a socket, or even mention another engine.
func TestNoEngineCanOrchestrateAnotherEngine(t *testing.T) {
	root := filepath.Join(repoRoot(), "engines")
	spawn := regexp.MustCompile(`subprocess|os\.system|os\.exec|\bpopen\b|Command::new|std::process|ProcessBuilder|Runtime\.getRuntime|\bexecv|\bfork\(|\bsystem\(|import socket|std::net|<sys/socket\.h>|java\.net\.|import requests|urllib\.request|asyncio\.open_connection`)
	names := []string{"gemini-engine", "gemini_engine", "answer-verification-rust", "answer-verification-cpp", "hqm_verify_rust", "hqm_answer_verification_cpp", "question-export", "questionexport"}
	files := 0
	walk(t, root, buildDirs, func(p, rel, c string) {
		ext := filepath.Ext(rel)
		if ext != ".py" && ext != ".rs" && ext != ".cpp" && ext != ".hpp" && ext != ".java" && ext != ".asm" {
			return
		}
		if strings.Contains(rel, "/tests/") || strings.HasSuffix(rel, "ProtocolTest.java") {
			return
		}
		files++
		check := c
		if rel == "python/gemini-engine/src/gemini_engine/client.py" {
			check = strings.ReplaceAll(c, "urllib.request", "") // the one HTTP client of the Gemini engine
		}
		if m := spawn.FindString(check); m != "" {
			t.Errorf("%s can start processes or open connections (%q): engines must only talk to Go over stdin/stdout", rel, m)
		}
		engineDir := strings.Join(strings.Split(rel, "/")[:2], "/") // <language>/<engine>
		own := map[string][]string{"python/gemini-engine": {"gemini-engine", "gemini_engine"}, "rust/answer-verification": {"answer-verification-rust", "hqm_verify_rust"},
			"cpp/answer-verification": {"answer-verification-cpp", "hqm_answer_verification_cpp"}, "java/question-export": {"question-export", "questionexport"}, "assembly/optimized-routines": {"hqm_asm"}}[engineDir]
		if own == nil {
			t.Errorf("%s: source file outside a known engine directory", rel)
			return
		}
		for _, n := range names {
			mine := false
			for _, o := range own {
				mine = mine || o == n
			}
			if !mine && strings.Contains(c, n) {
				t.Errorf("%s mentions another engine (%s)", rel, n)
			}
		}
	})
	if files < 8 {
		t.Fatalf("only %d engine source files scanned", files)
	}
}

// Only the scheduler may hand business tasks to the Engine Manager; the HTTP layer and everything else must go through it.
func TestOnlyTheSchedulerExecutesEngineInstructions(t *testing.T) {
	goProduction(t, func(rel, c string) {
		if strings.HasPrefix(rel, "internal/scheduler/") || strings.HasPrefix(rel, "internal/engine_manager/") {
			return
		}
		if regexp.MustCompile(`\.Execute\(`).MatchString(c) {
			t.Errorf("%s calls Execute directly; engine instructions must go through the Scheduler", rel)
		}
		if strings.Contains(c, "engine_manager.Instruction{") {
			t.Errorf("%s builds an engine instruction itself", rel)
		}
	})
}

func TestOnlyTheGeminiEngineReceivesGeminiSettings(t *testing.T) {
	root := filepath.Join(repoRoot(), "engines")
	count := 0
	walk(t, root, buildDirs, func(p, rel, c string) {
		if filepath.Base(rel) != "engine.json" {
			return
		}
		count++
		hasPass := strings.Contains(c, `"env_passthrough": [`) && !strings.Contains(c, `"env_passthrough": []`)
		isGemini := strings.Contains(rel, "gemini-engine")
		if hasPass != isGemini {
			t.Errorf("%s: environment pass-through must be exactly the Gemini engine's (has=%v)", rel, hasPass)
		}
	})
	if count != 4 {
		t.Fatalf("expected 4 engine manifests, found %d", count)
	}
}

func TestLanguageRulesOfTheArchitecture(t *testing.T) {
	root := repoRoot()
	walk(t, root, buildDirs, func(p, rel, c string) {
		switch filepath.Ext(rel) {
		case ".ts", ".tsx", ".mts", ".cts":
			t.Errorf("%s: TypeScript is not allowed", rel)
		case ".c", ".h":
			t.Errorf("%s: C is excluded from the architecture (use C++)", rel)
		}
		if filepath.Base(rel) == "tsconfig.json" {
			t.Errorf("%s: TypeScript is not allowed", rel)
		}
	})
	for _, p := range []string{"engines/python/gemini-engine/requirements.txt", "engines/rust/answer-verification/Cargo.toml", "engines/cpp/answer-verification/CMakeLists.txt",
		"engines/java/question-export/build.sh", "engines/assembly/optimized-routines/README.md", "backend/go-orchestrator/go.mod", "frontend/index.html"} {
		if _, err := os.Stat(filepath.Join(root, p)); err != nil {
			t.Errorf("architecture file missing: %s", p)
		}
	}
	// assembly is not linked into anything in Phase 1
	walk(t, root, buildDirs, func(p, rel, c string) {
		if strings.HasPrefix(rel, "engines/assembly/") || strings.HasSuffix(rel, ".md") || strings.HasPrefix(rel, "backend/go-orchestrator/tests/") || strings.HasPrefix(rel, "tests/") {
			return
		}
		if strings.Contains(c, "libhqm_asm") || strings.Contains(c, "hqm_asm_abi_version") {
			t.Errorf("%s links or references the assembly module", rel)
		}
	})
}

// .env.example must document exactly the variables the code reads - no stale names, nothing undocumented.
// "The code" is everything that reads the environment: the Go configuration (config.go, ai.go), the frontend build and - since the AI
// engine reads the provider settings itself - the Python engine's config.py. Provider variables are built from a pattern
// (AI_<PROVIDER>_DEFAULT_MODEL ...), so the pattern is expanded for every provider before comparing.
func TestEnvExampleMatchesTheCode(t *testing.T) {
	root := repoRoot()
	ex, err := os.ReadFile(filepath.Join(root, ".env.example"))
	if err != nil {
		t.Fatal(err)
	}
	documented := map[string]bool{}
	for _, m := range regexp.MustCompile(`(?m)^#?\s*([A-Z][A-Z0-9_]{2,})=`).FindAllStringSubmatch(string(ex), -1) {
		documented[m[1]] = true
	}
	var code strings.Builder
	for _, f := range [][]string{
		{"backend", "go-orchestrator", "internal", "config", "config.go"}, {"backend", "go-orchestrator", "internal", "config", "ai.go"},
		{"frontend", "scripts", "build.mjs"}, {"engines", "python", "gemini-engine", "src", "gemini_engine", "config.py"},
	} {
		b, rerr := os.ReadFile(filepath.Join(append([]string{root}, f...)...))
		if rerr != nil {
			t.Fatal(rerr)
		}
		code.Write(b)
		code.WriteString("\n")
	}
	src := code.String()
	read := map[string]bool{}
	for _, m := range regexp.MustCompile(`get\("([A-Z][A-Z0-9_]+)"\)|process\.env\.([A-Z][A-Z0-9_]+)`).FindAllStringSubmatch(src, -1) {
		for _, g := range m[1:] {
			if g != "" {
				read[g] = true
			}
		}
	}
	// per-provider names: Go get("AI_"+up+"_X") and Python get(f"AI_{up}_X")
	providers := []string{"GEMINI", "OPENAI", "GROQ"}
	for _, m := range regexp.MustCompile(`get\("AI_"\s*\+\s*up\s*\+\s*"_([A-Z_]+)"\)|get\(f"AI_\{up\}_([A-Z_]+)"\)`).FindAllStringSubmatch(src, -1) {
		suffix := m[1] + m[2]
		for _, p := range providers {
			if suffix == "REASONING_EFFORT" && p == "GEMINI" {
				continue // Gemini has a thinking level instead
			}
			read["AI_"+p+"_"+suffix] = true
		}
	}
	// API key families: <PROVIDER>_API_KEY and <PROVIDER>_API_KEY_<n> (any n; the example shows 1-3)
	for _, p := range providers {
		for _, n := range []string{"", "_1", "_2", "_3"} {
			read[p+"_API_KEY"+n] = true
		}
	}
	for _, n := range []string{"HYBRID_PORT", "HYBRID_BIND", "HYBRID_SSO_SECRET_", "NODE_ENV"} {
		delete(read, n) // intentionally undocumented: alias of PORT / local-only bind address / none / set by the platform
	}
	delete(read, "HYBRID_DB_ALLOW_NONEMPTY") // deprecated: still tolerated (it only logs a warning) but must not be documented or required
	for _, p := range providers {
		delete(read, "AI_"+p+"_BASE_URL") // test-only endpoint override (loopback only, ignored in production): deliberately undocumented
	}
	for n := range documented {
		if !read[n] {
			t.Errorf(".env.example documents %s but nothing reads it", n)
		}
	}
	for n := range read {
		if !documented[n] {
			t.Errorf("the code reads %s but .env.example does not document it", n)
		}
	}
	if documented["HYBRID_DB_ALLOW_NONEMPTY"] || strings.Contains(string(ex), "must start with \"hybrid\"") || strings.Contains(string(ex), "no request is ever sent") {
		t.Error(".env.example still contains an obsolete Phase 1 instruction")
	}
}
