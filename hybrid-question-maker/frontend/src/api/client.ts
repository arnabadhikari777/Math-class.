import type { ApiEnvelope, EnginesData, HealthData, Job, JobOptions, Question, QuestionPatch, QuestionSet, SessionInfo, StructuredContent } from "./types";

/** Public settings only. The API base URL is not a secret; the access key is typed by the user at run time. */
export interface RuntimeConfig {
  apiBaseUrl: string;
  /** returns the current bearer token (a Math Class sign-in session, or a developer API key), or "" */
  getKey?: () => string;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export type UploadProgress = (loaded: number, total: number) => void;

export class ApiClient {
  constructor(private readonly config: RuntimeConfig) {}

  private url(path: string): string {
    const base = this.config.apiBaseUrl.endsWith("/") ? this.config.apiBaseUrl : this.config.apiBaseUrl + "/";
    return new URL(path.replace(/^\//, ""), base).toString();
  }

  private headers(extra: Record<string, string> = {}): Record<string, string> {
    const key = this.config.getKey?.() ?? "";
    return { Accept: "application/json", ...(key ? { Authorization: `Bearer ${key}` } : {}), ...extra };
  }

  private async parse<T>(response: Response): Promise<T> {
    let body: ApiEnvelope<T> | null = null;
    try {
      body = (await response.json()) as ApiEnvelope<T>;
    } catch {
      /* not JSON */
    }
    if (!body || typeof body !== "object" || !("ok" in body)) {
      throw new ApiError(response.status, "bad_response", `Unexpected response from the server (HTTP ${response.status})`);
    }
    if (!body.ok) throw new ApiError(response.status, body.error.code, body.error.message, body.error.request_id);
    return body.data;
  }

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    let response: Response;
    try {
      response = await fetch(this.url(path), {
        method,
        headers: this.headers(body !== undefined ? { "Content-Type": "application/json" } : {}),
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new ApiError(0, "network_error", "Could not reach the server. Check your connection and the API address.");
    }
    return this.parse<T>(response);
  }

  /** Single sign-on: trade the 60-second launch token from Math Class for a session. No credentials are sent. */
  exchangeLaunchToken(token: string): Promise<SessionInfo> {
    return this.request("POST", "api/v1/auth/sso/exchange", { token });
  }
  refreshSession(): Promise<{ session_token: string; expires_at: string }> {
    return this.request("POST", "api/v1/auth/session/refresh");
  }

  // ---- question bank ----
  listSets(): Promise<{ sets: QuestionSet[] }> {
    return this.request("GET", "api/v1/question-sets");
  }
  getSet(id: string): Promise<QuestionSet> {
    return this.request("GET", `api/v1/question-sets/${encodeURIComponent(id)}`);
  }
  listQuestions(query: Record<string, string | number | boolean | undefined>): Promise<{ questions: Question[]; total: number }> {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== "") q.set(k, String(v));
    return this.request("GET", `api/v1/questions?${q.toString()}`);
  }
  createQuestion(body: QuestionPatch & { set_id?: string }): Promise<Question> {
    return this.request("POST", "api/v1/questions", body);
  }
  patchQuestion(id: string, body: QuestionPatch): Promise<Question> {
    return this.request("PATCH", `api/v1/questions/${encodeURIComponent(id)}`, body);
  }
  deleteQuestion(id: string): Promise<{ deleted: number }> {
    return this.request("DELETE", `api/v1/questions/${encodeURIComponent(id)}`);
  }
  deleteQuestions(ids: string[]): Promise<{ deleted: number }> {
    return this.request("POST", "api/v1/questions/bulk-delete", { ids });
  }

  health(): Promise<HealthData> {
    return this.request("GET", "api/v1/health");
  }
  engines(check = true): Promise<EnginesData> {
    return this.request("GET", `api/v1/engines${check ? "?check=true" : ""}`);
  }
  listJobs(limit = 30): Promise<{ jobs: Job[]; count: number }> {
    return this.request("GET", `api/v1/jobs?limit=${limit}`);
  }
  getJob(id: string): Promise<Job> {
    return this.request("GET", `api/v1/jobs/${encodeURIComponent(id)}`);
  }
  getResult(id: string): Promise<StructuredContent> {
    return this.request("GET", `api/v1/jobs/${encodeURIComponent(id)}/result`);
  }
  cancel(id: string): Promise<Job> {
    return this.request("POST", `api/v1/jobs/${encodeURIComponent(id)}/cancel`);
  }
  retry(id: string): Promise<Job> {
    return this.request("POST", `api/v1/jobs/${encodeURIComponent(id)}/retry`);
  }
  /** Pipeline D on text or an earlier job's content (no files). */
  createAiJob(options: JobOptions): Promise<Job> {
    return this.request("POST", "api/v1/jobs", { pipeline: "ai", options });
  }

  /** Upload files (multipart) and start a pipeline. Uses XHR in browsers for upload progress, fetch elsewhere. */
  async createJob(files: File[], options: JobOptions, onProgress?: UploadProgress): Promise<Job> {
    const form = new FormData();
    form.append("options", JSON.stringify(options));
    for (const f of files) form.append("files", f, f.name);
    if (typeof XMLHttpRequest !== "undefined" && onProgress) return this.xhrUpload(form, onProgress);
    let response: Response;
    try {
      response = await fetch(this.url("api/v1/jobs"), { method: "POST", headers: this.headers(), body: form });
    } catch {
      throw new ApiError(0, "network_error", "Upload failed: could not reach the server.");
    }
    return this.parse<Job>(response);
  }

  private xhrUpload(form: FormData, onProgress: UploadProgress): Promise<Job> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", this.url("api/v1/jobs"));
      for (const [k, v] of Object.entries(this.headers())) xhr.setRequestHeader(k, v);
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded, e.total);
      xhr.onerror = () => reject(new ApiError(0, "network_error", "Upload failed: could not reach the server."));
      xhr.onabort = () => reject(new ApiError(0, "aborted", "Upload cancelled."));
      xhr.onload = () => {
        try {
          const body = JSON.parse(xhr.responseText) as ApiEnvelope<Job>;
          if (body.ok) resolve(body.data);
          else reject(new ApiError(xhr.status, body.error.code, body.error.message, body.error.request_id));
        } catch {
          reject(new ApiError(xhr.status, "bad_response", `Unexpected response from the server (HTTP ${xhr.status})`));
        }
      };
      xhr.send(form);
    });
  }

  /** Downloads an output file (page image, crop ...) with the access key; returns a Blob. */
  async fileBlob(urlPath: string): Promise<Blob> {
    let response: Response;
    try {
      response = await fetch(this.url(urlPath.replace(/^\//, "")), { headers: this.headers() });
    } catch {
      throw new ApiError(0, "network_error", "Could not download the file.");
    }
    if (!response.ok) throw new ApiError(response.status, "download_failed", `Download failed (HTTP ${response.status})`);
    return response.blob();
  }
}
