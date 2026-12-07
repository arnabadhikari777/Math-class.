package tests

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/workspace"
)

func envOf(m map[string]string) func(string) string { return func(k string) string { return m[k] } }

func goodProd() map[string]string {
	return map[string]string{
		"HYBRID_ENV": "production", "HYBRID_SECRET_KEY": strings.Repeat("s", 40), "INTERNAL_API_SECRET": strings.Repeat("i", 40),
		"HYBRID_MONGODB_URI": "mongodb+srv://user:pw@cluster.example.net/", "HYBRID_DATABASE_NAME": "hybrid_question_maker",
		"HYBRID_API_KEYS": "alice:" + strings.Repeat("a", 32) + ",ops:" + strings.Repeat("r", 32), "HYBRID_ALLOWED_ORIGINS": "https://hqm-frontend.onrender.com/",
		"HYBRID_SSO_SECRET": strings.Repeat("o", 40),
	}
}

func TestConfigProductionValid(t *testing.T) {
	c, err := config.Load(envOf(goodProd()))
	if err != nil || len(c.APIKeys) != 2 || c.AllowedOrigins[0] != "https://hqm-frontend.onrender.com" || c.Addr != ":8080" || c.MaxJobs != 2 {
		t.Fatalf("%v %+v", err, c)
	}
	m := goodProd()
	m["PORT"] = "10000"
	if c, _ = config.Load(envOf(m)); c.Addr != ":10000" {
		t.Fatalf("PORT not honoured: %s", c.Addr)
	}
}

func TestConfigRejectsUnsafeSettingsWithoutLeakingSecrets(t *testing.T) {
	cases := map[string]func(map[string]string){
		"short secret":     func(m map[string]string) { m["HYBRID_SECRET_KEY"] = "short" },
		"same secrets":     func(m map[string]string) { m["INTERNAL_API_SECRET"] = m["HYBRID_SECRET_KEY"] },
		"foreign database": func(m map[string]string) { m["HYBRID_DATABASE_NAME"] = "math_class" },
		"no mongo":         func(m map[string]string) { delete(m, "HYBRID_MONGODB_URI") },
		"http uri":         func(m map[string]string) { m["HYBRID_MONGODB_URI"] = "http://x" },
		"wildcard cors":    func(m map[string]string) { m["HYBRID_ALLOWED_ORIGINS"] = "*" },
		"auth disabled":    func(m map[string]string) { m["HYBRID_AUTH_DISABLED"] = "1" },
		"memory store":     func(m map[string]string) { m["HYBRID_STORE"] = "memory" },
		"no sign-in":       func(m map[string]string) { delete(m, "HYBRID_API_KEYS"); delete(m, "HYBRID_SSO_SECRET") },
		"bad key format":   func(m map[string]string) { m["HYBRID_API_KEYS"] = "alice" + strings.Repeat("a", 32) },
		"short api key":    func(m map[string]string) { m["HYBRID_API_KEYS"] = "alice:tooshort" },
		"short sso secret": func(m map[string]string) { m["HYBRID_SSO_SECRET"] = "tooshort" },
		"sso equals other": func(m map[string]string) { m["HYBRID_SSO_SECRET"] = m["HYBRID_SECRET_KEY"] },
		"bad port":         func(m map[string]string) { m["PORT"] = "99999" },
		"bad limit":        func(m map[string]string) { m["HYBRID_MAX_JOBS"] = "0" },
		"bad env":          func(m map[string]string) { m["HYBRID_ENV"] = "staging" },
	}
	for name, mod := range cases {
		m := goodProd()
		mod(m)
		_, err := config.Load(envOf(m))
		if err == nil {
			t.Errorf("%s: expected an error", name)
			continue
		}
		for _, secret := range []string{strings.Repeat("s", 40), strings.Repeat("i", 40), strings.Repeat("a", 32), strings.Repeat("o", 40), "pw@cluster"} {
			if strings.Contains(err.Error(), secret) {
				t.Errorf("%s: error leaks a secret value", name)
			}
		}
	}
	dev, err := config.Load(envOf(map[string]string{"HYBRID_ENV": "development", "HYBRID_STORE": "memory", "HYBRID_AUTH_DISABLED": "1"}))
	if err != nil || !dev.UseMemoryStore || !dev.AuthDisabled {
		t.Fatalf("development config: %v", err)
	}
}

func TestWorkspaceDetectsByContentAndSavesSafely(t *testing.T) {
	ws, err := workspace.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	pdf, _ := os.ReadFile(filepath.Join(fixturesDir, "text_en.pdf"))
	png, _ := os.ReadFile(filepath.Join(fixturesDir, "en_math.png"))
	fi, err := ws.SaveUpload("job-0123456789", 0, `C:\evil\..\..\paper<1>.pdf`, bytes.NewReader(pdf), 1<<20)
	if err != nil || fi.Kind != "pdf" || fi.Name != "paper1.pdf" || !strings.HasPrefix(fi.Path, "jobs/job-0123456789/upload/001.pdf") {
		t.Fatalf("%v %+v", err, fi)
	}
	if fi, err = ws.SaveUpload("job-0123456789", 1, "renamed.pdf", bytes.NewReader(png), 1<<20); err != nil || fi.Kind != "image" || !strings.HasSuffix(fi.Path, ".png") {
		t.Fatalf("content, not the file name, decides the type: %v %+v", err, fi)
	}
	if _, err = ws.SaveUpload("job-0123456789", 2, "x.pdf", bytes.NewReader([]byte("<html>")), 1<<20); err != workspace.ErrUnsupportedType {
		t.Fatalf("%v", err)
	}
	if _, err = ws.SaveUpload("job-0123456789", 3, "x.pdf", bytes.NewReader(pdf), 100); err != workspace.ErrTooLarge {
		t.Fatalf("%v", err)
	}
	if _, err = os.Stat(filepath.Join(ws.Root, "jobs/job-0123456789/upload/004.pdf")); !os.IsNotExist(err) {
		t.Fatal("oversize upload must be removed")
	}
	if _, err = ws.SaveUpload("../escape", 0, "x.pdf", bytes.NewReader(pdf), 1<<20); err == nil {
		t.Fatal("invalid job id accepted")
	}
	if st, _ := os.Stat(ws.Root); st.Mode().Perm() != 0o700 {
		t.Fatalf("work dir permissions %v", st.Mode().Perm())
	}
}

func TestWorkspacePathResolution(t *testing.T) {
	ws, _ := workspace.Open(t.TempDir())
	outside := t.TempDir()
	_ = os.WriteFile(filepath.Join(outside, "secret"), []byte("x"), 0o600)
	if err := os.Symlink(outside, filepath.Join(ws.Root, "jobs", "link")); err != nil {
		t.Skip("symlinks unavailable")
	}
	for _, bad := range []string{"", "/etc/passwd", "../x", "jobs/../../x", "jobs/link/secret", "a\x00b", `\windows`} {
		if _, err := ws.Abs(bad); err == nil {
			t.Errorf("%q must be refused", bad)
		}
	}
	if p, err := ws.Abs("jobs/ok/file.txt"); err != nil || !strings.HasPrefix(p, ws.Root) {
		t.Fatalf("%v %v", p, err)
	}
}

func TestMemoryStoreContract(t *testing.T) {
	s := jobs.NewMemory()
	ctx := context.Background()
	a, _ := s.Create(ctx, jobs.NewJob("e", "o", "alice"))
	b, _ := s.Create(ctx, jobs.NewJob("e", "o", "bob"))
	if l, _ := s.List(ctx, "alice", false, 10); len(l) != 1 || l[0].JobID != a.JobID {
		t.Fatalf("%+v", l)
	}
	if l, _ := s.List(ctx, "alice", true, 10); len(l) != 2 {
		t.Fatalf("admin list %+v", l)
	}
	_, _ = s.Transition(ctx, a.JobID, jobs.Running, nil)
	j, _ := s.RequestCancel(ctx, a.JobID)
	if !j.CancelRequested {
		t.Fatal("cancel flag not set")
	}
	if n, _ := s.FailInterrupted(ctx, "2000-01-01T00:00:00Z"); n != 0 {
		t.Fatalf("jobs with a fresh heartbeat belong to a live instance and must be left alone, got %d", n)
	}
	if n, _ := s.FailInterrupted(ctx, time.Now().Add(time.Hour).UTC().Format(time.RFC3339)); n != 2 {
		t.Fatalf("both stale non-terminal jobs must be failed on restart, got %d", n)
	}
	if got, _ := s.Get(ctx, b.JobID); got.Status != jobs.Failed || got.Error.Code != "interrupted" || !got.Error.Retryable {
		t.Fatalf("%+v", got)
	}
	if ex, _ := s.Expired(ctx, time.Now().Add(time.Hour).UTC().Format(time.RFC3339), 10); len(ex) != 2 {
		t.Fatalf("%d", len(ex))
	}
	if err := s.Update(ctx, "missing", jobs.Update{}); err != jobs.ErrNotFound {
		t.Fatalf("%v", err)
	}
}

func TestConfigRejectsMongoPlaceholdersAndKeepsRealUris(t *testing.T) {
	bad := []string{
		"mongodb+srv://myUser:<db_password>@cluster0.abcde.mongodb.net/",
		"mongodb+srv://USERNAME:PASSWORD@CLUSTER.mongodb.net/",
		"mongodb+srv://alice:secret@cluster.mongodb.net/?appName=<name>",
	}
	for _, uri := range bad {
		m := goodProd()
		m["HYBRID_MONGODB_URI"] = uri
		_, err := config.Load(envOf(m))
		if err == nil || !strings.Contains(err.Error(), "placeholder") {
			t.Errorf("%q: expected a placeholder error, got %v", uri, err)
			continue
		}
		if strings.Contains(err.Error(), "secret") || strings.Contains(err.Error(), "db_password") {
			t.Errorf("error repeats part of the URI: %v", err)
		}
	}
	for _, uri := range []string{"mongodb://root:password@localhost:27017/", "mongodb+srv://alice:p%40ss%3Aw0rd@cluster0.abcde.mongodb.net/?retryWrites=true&w=majority"} {
		m := goodProd()
		m["HYBRID_MONGODB_URI"] = uri
		if _, err := config.Load(envOf(m)); err != nil {
			t.Errorf("%q should be accepted: %v", uri, err)
		}
	}
	if c, _ := config.Load(envOf(goodProd())); len(c.RequiredEngines) != 5 {
		t.Fatalf("the five engines (including mcq-engine) must be required: %v", c.RequiredEngines)
	}
}

func TestValidateURIReportsTypoWithoutLeakingPassword(t *testing.T) {
	if err := jobs.ValidateURI("mongodb+srv://alice:p%40ss@cluster0.abcde.mongodb.net/?retryWrites=true"); err != nil {
		t.Fatalf("valid URI rejected: %v", err)
	}
	for _, uri := range []string{"mongodb://alice:Sup3r@Secret@host.example.net/", "mongodb://alice:Sup3rSecret@host.example.net:notaport/"} {
		err := jobs.ValidateURI(uri)
		if err == nil {
			t.Errorf("%q: expected an error", uri)
			continue
		}
		if strings.Contains(err.Error(), "Sup3r") {
			t.Errorf("error leaks the password: %v", err)
		}
	}
}

func TestConfigSingleSignOn(t *testing.T) {
	m := goodProd()
	delete(m, "HYBRID_API_KEYS") // sign-in through Math Class alone is a valid setup
	c, err := config.Load(envOf(m))
	if err != nil || c.SSOIssuer != "math-class" || c.SSOAudience != "hybrid-question-maker" || c.SessionTTL.Hours() != 2 || len(c.SessionSecret) < 32 {
		t.Fatalf("%v %+v", err, c)
	}
	m = goodProd()
	delete(m, "HYBRID_API_KEYS")
	delete(m, "HYBRID_SSO_SECRET")
	if _, err := config.Load(envOf(m)); err == nil {
		t.Fatal("no way to sign in must be rejected")
	}
	m = goodProd()
	m["HYBRID_SESSION_MINUTES"], m["HYBRID_SSO_ISSUER"] = "30", "my-school"
	if c, err := config.Load(envOf(m)); err != nil || c.SessionTTL.Minutes() != 30 || c.SSOIssuer != "my-school" {
		t.Fatalf("%v", err)
	}
	// the legacy name:role:key form still loads, the role is ignored
	m = goodProd()
	m["HYBRID_API_KEYS"] = "alice:admin:" + strings.Repeat("a", 32)
	if c, err := config.Load(envOf(m)); err != nil || c.APIKeys[0].Key != strings.Repeat("a", 32) {
		t.Fatalf("%v", err)
	}
}
