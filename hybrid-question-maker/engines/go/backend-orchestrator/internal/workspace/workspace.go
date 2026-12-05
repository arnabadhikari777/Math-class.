// Package workspace manages the shared work directory: per-job folders, validated uploads, safe path resolution
// and cleanup. Engines only ever see paths relative to the root (exported as HYBRID_WORK_DIR).
package workspace

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
	"unicode"

	"hybridquestionmaker/orchestrator/internal/jobs"
)

var (
	ErrUnsupportedType = errors.New("unsupported file type (allowed: PDF, PNG, JPEG, TIFF, BMP, WebP)")
	ErrTooLarge        = errors.New("file is too large")
	ErrEmptyFile       = errors.New("file is empty")
	ErrPathEscape      = errors.New("path escapes the work directory")
	jobIDRe            = regexp.MustCompile(`^[A-Za-z0-9._-]{8,64}$`)
)

type Workspace struct{ Root string }

// Open creates (0700) and resolves the work directory.
func Open(root string) (*Workspace, error) {
	abs, err := filepath.Abs(root)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(abs, 0o700); err != nil {
		return nil, fmt.Errorf("work directory: %w", err)
	}
	real, err := filepath.EvalSymlinks(abs)
	if err != nil {
		return nil, err
	}
	if err := os.Chmod(real, 0o700); err != nil { // uploads are private to the service user even if the folder pre-existed
		return nil, fmt.Errorf("work directory permissions: %w", err)
	}
	if err := os.MkdirAll(filepath.Join(real, "jobs"), 0o700); err != nil {
		return nil, err
	}
	return &Workspace{Root: real}, nil
}

func ValidJobID(id string) bool { return jobIDRe.MatchString(id) }

// JobRel is the work-dir-relative folder of a job.
func JobRel(id string) string { return "jobs/" + id }

// Abs resolves a work-dir-relative path, refusing absolute paths, "..", and symlinks leaving the root.
func (w *Workspace) Abs(rel string) (string, error) {
	if rel == "" || strings.ContainsRune(rel, 0) || filepath.IsAbs(rel) || strings.HasPrefix(rel, "/") || strings.HasPrefix(rel, `\`) {
		return "", ErrPathEscape
	}
	clean := filepath.Clean(filepath.FromSlash(rel))
	if clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", ErrPathEscape
	}
	p := filepath.Join(w.Root, clean)
	if real, err := filepath.EvalSymlinks(p); err == nil {
		p = real
	} else if !errors.Is(err, os.ErrNotExist) {
		return "", err
	}
	if p != w.Root && !strings.HasPrefix(p, w.Root+string(filepath.Separator)) {
		return "", ErrPathEscape
	}
	return p, nil
}

type fileType struct{ Kind, Ext, Media string }

// Detect identifies an upload by its content (never by its file name or declared content type).
func Detect(head []byte) (fileType, bool) {
	switch {
	case bytes.Contains(head[:min(len(head), 1024)], []byte("%PDF-")):
		return fileType{"pdf", "pdf", "application/pdf"}, true
	case bytes.HasPrefix(head, []byte("\x89PNG\r\n\x1a\n")):
		return fileType{"image", "png", "image/png"}, true
	case bytes.HasPrefix(head, []byte{0xFF, 0xD8, 0xFF}):
		return fileType{"image", "jpg", "image/jpeg"}, true
	case bytes.HasPrefix(head, []byte("II*\x00")) || bytes.HasPrefix(head, []byte("MM\x00*")):
		return fileType{"image", "tif", "image/tiff"}, true
	case bytes.HasPrefix(head, []byte("BM")) && len(head) > 14:
		return fileType{"image", "bmp", "image/bmp"}, true
	case len(head) >= 12 && string(head[:4]) == "RIFF" && string(head[8:12]) == "WEBP":
		return fileType{"image", "webp", "image/webp"}, true
	}
	return fileType{}, false
}

// DisplayName reduces a client file name to something safe to show (it is never used as a path).
func DisplayName(name string) string {
	name = name[strings.LastIndexAny(name, `/\`)+1:]
	var b strings.Builder
	for _, r := range name {
		if unicode.IsControl(r) || r == '<' || r == '>' || r == '"' {
			continue
		}
		b.WriteRune(r)
	}
	out := strings.TrimSpace(b.String())
	if r := []rune(out); len(r) > 120 {
		out = string(r[:120])
	}
	if out == "" {
		out = "upload"
	}
	return out
}

// SaveUpload streams one upload into jobs/<id>/upload/NNN.<ext> after validating size and content type.
func (w *Workspace) SaveUpload(jobID string, index int, clientName string, r io.Reader, maxBytes int64) (jobs.FileInfo, error) {
	if !ValidJobID(jobID) {
		return jobs.FileInfo{}, errors.New("invalid job id")
	}
	br := bufio.NewReaderSize(r, 64<<10)
	head, _ := br.Peek(1100)
	if len(head) == 0 {
		return jobs.FileInfo{}, ErrEmptyFile
	}
	ft, ok := Detect(head)
	if !ok {
		return jobs.FileInfo{}, ErrUnsupportedType
	}
	dir := filepath.Join(w.Root, "jobs", jobID, "upload")
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return jobs.FileInfo{}, err
	}
	rel := fmt.Sprintf("jobs/%s/upload/%03d.%s", jobID, index+1, ft.Ext)
	abs := filepath.Join(w.Root, filepath.FromSlash(rel))
	f, err := os.OpenFile(abs, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return jobs.FileInfo{}, err
	}
	n, err := io.Copy(f, io.LimitReader(br, maxBytes+1))
	cerr := f.Close()
	if err == nil {
		err = cerr
	}
	if err == nil && n > maxBytes {
		err = ErrTooLarge
	}
	if err != nil {
		_ = os.Remove(abs)
		return jobs.FileInfo{}, err
	}
	return jobs.FileInfo{Name: DisplayName(clientName), Kind: ft.Kind, SizeBytes: n, Path: rel}, nil
}

// CopyUploads duplicates a job's upload files into a new job folder (used by retry).
func (w *Workspace) CopyUploads(files []jobs.FileInfo, newJobID string) ([]jobs.FileInfo, error) {
	var out []jobs.FileInfo
	for i, fi := range files {
		src, err := w.Abs(fi.Path)
		if err != nil {
			return nil, err
		}
		in, err := os.Open(src)
		if err != nil {
			return nil, fmt.Errorf("original upload is no longer available: %w", err)
		}
		nf, err := w.SaveUpload(newJobID, i, fi.Name, in, fi.SizeBytes+1)
		_ = in.Close()
		if err != nil {
			return nil, err
		}
		out = append(out, nf)
	}
	return out, nil
}

func (w *Workspace) RemoveJob(jobID string) error {
	if !ValidJobID(jobID) {
		return errors.New("invalid job id")
	}
	return os.RemoveAll(filepath.Join(w.Root, "jobs", jobID))
}

// Cleanup deletes work folders (and, via onRemoved, records) of terminal jobs older than ttl. Returns how many.
func (w *Workspace) Cleanup(ctx context.Context, store jobs.Store, ttl time.Duration, onRemoved func(id string)) (int, error) {
	cutoff := time.Now().Add(-ttl).UTC().Format(time.RFC3339)
	old, err := store.Expired(ctx, cutoff, 200)
	if err != nil {
		return 0, err
	}
	n := 0
	for _, j := range old {
		if _, statErr := os.Stat(filepath.Join(w.Root, "jobs", j.JobID)); os.IsNotExist(statErr) {
			continue // already cleaned
		}
		if err := w.RemoveJob(j.JobID); err == nil {
			n++
			if onRemoved != nil {
				onRemoved(j.JobID)
			}
		}
	}
	return n, nil
}
