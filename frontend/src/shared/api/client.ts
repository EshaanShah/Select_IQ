import type {
  AnalysisStarted,
  ImportResult,
  Interpretation,
  InterpretationStarted,
  ProjectCreated,
  ProjectStatus,
  ProjectSummary,
  PromptTargetResult,
  Proposal,
  SatisfactionFeedback,
  SampleGallery,
} from "../types";

const apiBaseUrl = import.meta.env.VITE_SELECTIQ_API_URL ?? "http://localhost:8000";
// B-15: the public demo build sets an empty API URL; the API then serves this page itself.
export const servedBySharedServer = apiBaseUrl === "";
// The API identifies each browser by an HttpOnly visitor cookie (B-13). The API runs on a
// different origin than the page, so every request must opt in to sending it.
export const withVisitor = (init?: RequestInit): RequestInit => ({ ...init, credentials: "include" });

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl}${path}`, withVisitor(init));
  } catch {
    throw new ApiError(
      apiBaseUrl
        ? `SelectIQ cannot reach its local API at ${apiBaseUrl}. Start it with scripts/dev.sh and try again.`
        : "SelectIQ cannot reach its server. Check your connection and try again.",
      0,
    );
  }

  if (!response.ok) {
    let detail = `SelectIQ API request failed with status ${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === "string") detail = payload.detail;
    } catch {
      // The fallback includes the status when an upstream response is not JSON.
    }
    throw new ApiError(detail, response.status);
  }

  return (await response.json()) as T;
}

export function createProject(): Promise<ProjectCreated> {
  return apiRequest<ProjectCreated>("/projects", { method: "POST" });
}

export function listSampleGalleries(): Promise<SampleGallery[]> {
  return apiRequest<SampleGallery[]>("/sample-galleries");
}

export function createSampleProject(sampleId: string): Promise<ProjectStatus> {
  return apiRequest<ProjectStatus>(`/sample-galleries/${encodeURIComponent(sampleId)}/projects`, {
    method: "POST",
  });
}

export function listProjects(): Promise<ProjectSummary[]> {
  return apiRequest<ProjectSummary[]>("/projects");
}

export async function deleteProject(projectId: string): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl}/projects/${projectId}`, withVisitor({ method: "DELETE" }));
  } catch {
    throw new ApiError(
      apiBaseUrl
        ? `SelectIQ cannot reach its local API at ${apiBaseUrl}. Start it with scripts/dev.sh and try again.`
        : "SelectIQ cannot reach its server. Check your connection and try again.",
      0,
    );
  }
  if (!response.ok && response.status !== 404) {
    let detail = `The cull could not be deleted (status ${response.status}).`;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === "string") detail = payload.detail;
    } catch {
      // Keep the status-based message.
    }
    throw new ApiError(detail, response.status);
  }
}

export function getProjectStatus(projectId: string): Promise<ProjectStatus> {
  return apiRequest<ProjectStatus>(`/projects/${projectId}/status`);
}

// B-15: a public tunnel refuses large request bodies (Cloudflare's limit is 100 MB), and 30
// phone photos can exceed it. Photos are sent in batches of at most 40 MB.
const uploadBatchBytes = 40 * 1024 * 1024;

function uploadBatches(files: File[]): File[][] {
  const batches: File[][] = [];
  let current: File[] = [];
  let bytes = 0;
  for (const file of files) {
    if (current.length > 0 && bytes + file.size > uploadBatchBytes) {
      batches.push(current);
      current = [];
      bytes = 0;
    }
    current.push(file);
    bytes += file.size;
  }
  if (current.length > 0) batches.push(current);
  return batches;
}

export async function uploadPhotos(projectId: string, files: File[]): Promise<ImportResult> {
  let combined: ImportResult | null = null;
  for (const batch of uploadBatches(files)) {
    const formData = new FormData();
    batch.forEach((file) => formData.append("files", file, file.name));
    const result: ImportResult = await apiRequest<ImportResult>(`/projects/${projectId}/photos`, {
      method: "POST",
      body: formData,
    });
    combined = !combined
      ? result
      : {
          ...result, // the latest gallery totals and limits
          accepted: [...combined.accepted, ...result.accepted],
          rejected: [...combined.rejected, ...result.rejected],
          batchAcceptedCount: combined.batchAcceptedCount + result.batchAcceptedCount,
          batchRejectedCount: combined.batchRejectedCount + result.batchRejectedCount,
        };
  }
  if (!combined) throw new ApiError("Choose at least one photograph to import.", 0);
  return combined;
}

export function savePromptAndTarget(
  projectId: string,
  prompt: string,
  target: number,
): Promise<PromptTargetResult> {
  return apiRequest<PromptTargetResult>(`/projects/${projectId}/brief`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prompt, target }),
  });
}

export function startAnalysis(projectId: string): Promise<AnalysisStarted> {
  return apiRequest<AnalysisStarted>(`/projects/${projectId}/analyze`, { method: "POST" });
}

export function getInterpretation(projectId: string): Promise<Interpretation> {
  return apiRequest<Interpretation>(`/projects/${projectId}/interpretation`);
}

export function startInterpretation(projectId: string): Promise<InterpretationStarted> {
  return apiRequest<InterpretationStarted>(`/projects/${projectId}/interpretation`, {
    method: "POST",
  });
}

export async function getProposal(projectId: string): Promise<Proposal | null> {
  try {
    return await apiRequest<Proposal>(`/projects/${projectId}/recommendations`);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export function generateProposal(projectId: string): Promise<Proposal> {
  return apiRequest<Proposal>(`/projects/${projectId}/recommendations`, { method: "POST" });
}

export function removeFromSelection(projectId: string, photoId: string): Promise<Proposal> {
  return apiRequest<Proposal>(`/projects/${projectId}/recommendations/selection/${photoId}`, {
    method: "DELETE",
  });
}

export function restoreToSelection(projectId: string, photoId: string): Promise<Proposal> {
  return apiRequest<Proposal>(
    `/projects/${projectId}/recommendations/selection/${photoId}/restore`,
    { method: "POST" },
  );
}

export function exportUrl(projectId: string): string {
  return `${apiBaseUrl}/projects/${projectId}/recommendations/export`;
}

/**
 * Fetch the CSV and save it through a same-origin blob link. A plain cross-origin
 * <a download> is ignored by some browsers and shows a raw error page when the API fails.
 */
export async function downloadExport(projectId: string): Promise<string> {
  let response: Response;
  try {
    response = await fetch(exportUrl(projectId), withVisitor());
  } catch {
    throw new ApiError(
      apiBaseUrl
        ? `SelectIQ cannot reach its local API at ${apiBaseUrl}. Start it with scripts/dev.sh and try again.`
        : "SelectIQ cannot reach its server. Check your connection and try again.",
      0,
    );
  }
  if (!response.ok) {
    let detail = `The CSV export failed with status ${response.status}.`;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === "string") detail = payload.detail;
    } catch {
      // Keep the status-based message.
    }
    throw new ApiError(detail, response.status);
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const filename = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? `selectiq-${projectId.slice(0, 8)}.csv`;
  const blob = await response.blob();
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(href), 1000);
  return filename;
}

export function thumbnailUrl(projectId: string, photoId: string): string {
  return `${apiBaseUrl}/projects/${projectId}/photos/${photoId}/thumbnail`;
}

export function submitFeedback(
  projectId: string,
  rating: number,
  comment: string | null,
): Promise<SatisfactionFeedback> {
  return apiRequest<SatisfactionFeedback>(`/projects/${projectId}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rating, comment }),
  });
}

type NextComparisonSummary = { sequence: number; budget: number; completed: boolean };

export async function getComparisonProgress(
  projectId: string,
): Promise<{ completed: number; budget: number; done: boolean }> {
  const next = await apiRequest<NextComparisonSummary>(`/projects/${projectId}/comparisons/next`);
  return {
    completed: next.completed ? next.budget : next.sequence - 1,
    budget: next.budget,
    done: next.completed,
  };
}
