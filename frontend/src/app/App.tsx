import { ChangeEvent, useCallback, useEffect, useRef, useState } from "react";

import {
  ApiError,
  createProject,
  createSampleProject,
  getComparisonProgress,
  deleteProject,
  getProjectStatus,
  listProjects,
  listSampleGalleries,
  savePromptAndTarget,
  servedBySharedServer,
  startAnalysis,
  uploadPhotos,
} from "../shared/api/client";
import { InterpretationPanel } from "../features/creative-brief/InterpretationPanel";
import { ComparisonPage } from "../features/comparisons/ComparisonPage";
import { GuidedSteps, type ComparisonProgress } from "../features/evaluation/GuidedSteps";
import { FeedbackForm } from "../features/evaluation/FeedbackForm";
import { ProposalPanel } from "../features/gallery-review/ProposalPanel";
import { PhotoGallery } from "../shared/components/PhotoGallery";
import {
  briefProblem,
  characterCount,
  maxBriefLength,
  selectUploadableFiles,
} from "../shared/validation";
import type {
  AcceptedPhoto,
  AnalysisFailure,
  AnalysisStatus,
  ImportFailure,
  ProjectStatus,
  ProjectSummary,
  Proposal,
  SampleGallery,
} from "../shared/types";
import "./app.css";

const projectStorageKey = "selectiq.projectId";
// The kiosk default; the server's configured limit replaces it once a project reports it.
const defaultGalleryCapacity = Number(import.meta.env.VITE_SELECTIQ_MAX_GALLERY_SIZE) || 30;
const defaultMinGallerySize = 10;

export function App() {
  const projectToRestore = useRef(window.localStorage.getItem(projectStorageKey));
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [projectId, setProjectId] = useState<string | null>(() =>
    window.localStorage.getItem(projectStorageKey),
  );
  const [acceptedCount, setAcceptedCount] = useState(0);
  const [failures, setFailures] = useState<ImportFailure[]>([]);
  const [batchSummary, setBatchSummary] = useState<string | null>(null);
  const [selectionNotice, setSelectionNotice] = useState<string | null>(null);
  const [minGallerySize, setMinGallerySize] = useState(defaultMinGallerySize);
  const [galleryCapacity, setGalleryCapacity] = useState(defaultGalleryCapacity);
  const [recentProjects, setRecentProjects] = useState<ProjectSummary[] | null>(null);
  const [recentError, setRecentError] = useState<string | null>(null);
  const [samples, setSamples] = useState<SampleGallery[] | null>(null);
  const [samplesOpen, setSamplesOpen] = useState(false);
  const [samplesLoading, setSamplesLoading] = useState(false);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const [importingSample, setImportingSample] = useState<string | null>(null);
  const sampleImportInProgress = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [prompt, setPrompt] = useState("");
  const [target, setTarget] = useState("");
  const [briefBusy, setBriefBusy] = useState(false);
  const [briefError, setBriefError] = useState<string | null>(null);
  const [briefSaved, setBriefSaved] = useState(false);
  const [analysisStatus, setAnalysisStatus] = useState<AnalysisStatus>("idle");
  const [analysisCompleted, setAnalysisCompleted] = useState(0);
  const [analysisFailures, setAnalysisFailures] = useState<AnalysisFailure[]>([]);
  const [analysisModel, setAnalysisModel] = useState<string | null>(null);
  const [comparisonsStarted, setComparisonsStarted] = useState(false);
  const [comparisonProgress, setComparisonProgress] = useState<ComparisonProgress | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [photos, setPhotos] = useState<AcceptedPhoto[]>([]);
  const [activePath, setActivePath] = useState(() => normalizePath(window.location.pathname));

  const automaticStatus =
    ["queued", "running"].includes(analysisStatus)
      ? `Analyzing the gallery. ${analysisCompleted} of ${acceptedCount} photographs complete.`
      : activePath === "/compare"
        ? "Analysis complete. Comparisons are ready."
        : activePath === "/review"
          ? proposal
            ? "Proposal ready for review."
            : "Comparisons complete. Preparing the proposal."
          : "";

  const goTo = useCallback((path: string) => {
    const next = normalizePath(path);
    if (window.location.pathname !== next) window.history.pushState({}, "", next);
    setActivePath(next);
    if (!navigator.userAgent.includes("jsdom")) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }, []);

  const handleComparisonProgress = useCallback((progress: ComparisonProgress) => {
    setComparisonProgress(progress);
    if (progress.done) goTo("/review");
  }, [goTo]);

  function applyStatus(status: ProjectStatus) {
    setAcceptedCount(status.acceptedCount);
    if (typeof status.minGallerySize === "number") setMinGallerySize(status.minGallerySize);
    if (typeof status.maxGallerySize === "number") setGalleryCapacity(status.maxGallerySize);
    setFailures(status.failures);
    setPrompt(status.prompt ?? "");
    setTarget(status.target?.toString() ?? "");
    setBriefSaved(Boolean(status.prompt && status.target));
    setAnalysisStatus((current) =>
      status.analysisStatus === "idle" && current === "queued"
        ? current
        : (status.analysisStatus ?? "idle"),
    );
    setAnalysisCompleted(status.analysisCompleted ?? 0);
    setAnalysisFailures(status.analysisFailures ?? []);
    setAnalysisModel(status.analysisModel ?? null);
    setPhotos(status.photos ?? []);
    if (window.location.pathname === "/") {
      if (["completed", "queued", "running"].includes(status.analysisStatus ?? "")) goTo("/analysis");
      else if (status.acceptedCount > 0) goTo("/direction");
    }
  }

  useEffect(() => {
    const onPopState = () => setActivePath(normalizePath(window.location.pathname));
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    if (!projectId && activePath !== "/") goTo("/");
  }, [activePath, projectId]);

  // B-23c: when an analysis the visitor is watching finishes, move on to the comparisons.
  // A cull reopened after it finished stays on the AI reading until the visitor continues.
  const previousAnalysisStatus = useRef<AnalysisStatus>(analysisStatus);
  useEffect(() => {
    const previous = previousAnalysisStatus.current;
    previousAnalysisStatus.current = analysisStatus;
    const wasRunning = previous === "queued" || previous === "running";
    if (wasRunning && analysisStatus === "completed" && activePath === "/analysis") {
      setComparisonsStarted(true);
      goTo("/compare");
    }
  }, [analysisStatus, activePath, goTo]);

  useEffect(() => {
    if (!projectId || analysisStatus !== "completed" || comparisonsStarted) return;
    let cancelled = false;
    getComparisonProgress(projectId)
      .then((progress) => {
        if (!cancelled) setComparisonProgress(progress);
      })
      .catch(() => {
        // Progress is advisory; the comparison step reports its own errors when opened.
      });
    return () => {
      cancelled = true;
    };
  }, [analysisStatus, comparisonsStarted, projectId]);

  useEffect(() => {
    if (!projectId || projectId !== projectToRestore.current) return;
    let cancelled = false;
    getProjectStatus(projectId)
      .then((status) => {
        if (!cancelled) {
          applyStatus(status);
        }
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        if (reason instanceof ApiError && reason.status === 404) {
          window.localStorage.removeItem(projectStorageKey);
          setProjectId(null);
        } else {
          setError(reason instanceof Error ? reason.message : "The saved project could not be loaded.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  useEffect(() => {
    if (!projectId || !["queued", "running"].includes(analysisStatus)) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      getProjectStatus(projectId)
        .then((status) => {
          if (!cancelled) applyStatus(status);
        })
        .catch((reason) => {
          if (!cancelled) {
            setError(
              reason instanceof Error ? reason.message : "Analysis status could not be loaded.",
            );
          }
        });
    }, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [analysisStatus, projectId]);

  function chooseFiles(event: ChangeEvent<HTMLInputElement>) {
    const chosen = Array.from(event.target.files ?? []);
    // Clearing the value lets the same files or folder be chosen again.
    event.target.value = "";
    const selection = selectUploadableFiles(chosen, Math.max(galleryCapacity - acceptedCount, 0));
    const notices: string[] = [];
    if (selection.skippedNonJpeg > 0) {
      const shown = selection.skippedNames.slice(0, 3).join(", ");
      const more = selection.skippedNonJpeg > 3 ? ` and ${selection.skippedNonJpeg - 3} more` : "";
      notices.push(
        `Skipped ${selection.skippedNonJpeg} ${selection.skippedNonJpeg === 1 ? "file that is" : "files that are"} not JPEG (${shown}${more}). Only .jpg and .jpeg files are imported.`,
      );
    }
    if (selection.skippedOverCapacity > 0) {
      notices.push(
        `Only the first ${selection.files.length} JPEGs will be imported: this project holds ${galleryCapacity} photos, so ${selection.skippedOverCapacity} ${selection.skippedOverCapacity === 1 ? "was" : "were"} left out.`,
      );
    }
    setSelectedFiles(selection.files);
    setSelectionNotice(notices.length > 0 ? notices.join(" ") : null);
    setBatchSummary(null);
    setError(null);
  }

  async function submitGallery() {
    if (selectedFiles.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      let activeProjectId = projectId;
      if (!activeProjectId) {
        const project = await createProject();
        activeProjectId = project.projectId;
        window.localStorage.setItem(projectStorageKey, activeProjectId);
        setProjectId(activeProjectId);
      }
      const result = await uploadPhotos(activeProjectId, selectedFiles);
      setAcceptedCount(result.acceptedCount);
      if (typeof result.minGallerySize === "number") setMinGallerySize(result.minGallerySize);
      if (typeof result.maxGallerySize === "number") setGalleryCapacity(result.maxGallerySize);
      setFailures((current) => [...current, ...result.rejected]);
      setBatchSummary(
        `${result.batchAcceptedCount} accepted, ${result.batchRejectedCount} rejected in this upload.`,
      );
      setSelectedFiles([]);
      setSelectionNotice(null);
      setPhotos((current) => [...current, ...result.accepted]);
      setAnalysisStatus("idle");
      goTo("/direction");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The gallery could not be uploaded.");
    } finally {
      setBusy(false);
    }
  }

  async function toggleSamplePicker() {
    if (samplesOpen) {
      setSamplesOpen(false);
      return;
    }
    setSamplesOpen(true);
    setSampleError(null);
    if (samples !== null) return;
    setSamplesLoading(true);
    try {
      setSamples(await listSampleGalleries());
    } catch (reason) {
      setSampleError(reason instanceof Error ? reason.message : "Samples could not be loaded.");
    } finally {
      setSamplesLoading(false);
    }
  }

  async function importSample(sample: SampleGallery) {
    if (busy || sampleImportInProgress.current) return;
    sampleImportInProgress.current = true;
    setImportingSample(sample.id);
    setSampleError(null);
    setBusy(true);
    try {
      const status = await createSampleProject(sample.id);
      resetWorkspace();
      projectToRestore.current = null;
      window.localStorage.setItem(projectStorageKey, status.projectId);
      setProjectId(status.projectId);
      setSamplesOpen(false);
      applyStatus(status);
      goTo("/direction");
    } catch (reason) {
      setSampleError(reason instanceof Error ? reason.message : "The sample could not be imported.");
    } finally {
      sampleImportInProgress.current = false;
      setImportingSample(null);
      setBusy(false);
    }
  }

  async function submitPromptAndTarget() {
    setBriefError(null);
    setBriefSaved(false);
    const problem = briefProblem(prompt);
    if (problem) {
      setBriefError(problem);
      return;
    }
    if (!/^\d+$/.test(target)) {
      setBriefError("Target must be a positive whole number.");
      return;
    }
    const numericTarget = Number(target);
    if (acceptedCount < minGallerySize) {
      setBriefError(
        `Add at least ${minGallerySize - acceptedCount} more photographs first: a cull needs at least ${minGallerySize}.`,
      );
      return;
    }
    if (numericTarget < 1) {
      setBriefError("Target must be at least 1.");
      return;
    }
    if (numericTarget > acceptedCount) {
      setBriefError(`Target cannot exceed the ${acceptedCount} accepted photos.`);
      return;
    }
    if (numericTarget === acceptedCount) {
      setBriefError(
        `Target must be smaller than the ${acceptedCount} accepted photos; keeping every photo leaves nothing to cull.`,
      );
      return;
    }
    if (!projectId) {
      setBriefError("Create a project and upload photographs before saving your brief.");
      return;
    }
    setBriefBusy(true);
    try {
      const result = await savePromptAndTarget(projectId, prompt, numericTarget);
      setPrompt(result.prompt);
      setTarget(result.target.toString());
      setBriefSaved(true);
    } catch (reason) {
      setBriefError(reason instanceof Error ? reason.message : "The brief could not be saved.");
      setBriefBusy(false);
      return;
    }
    // B-23c: starting the cull also starts the analysis; no separate button.
    try {
      const started = await startAnalysis(projectId);
      setAnalysisStatus(started.analysisStatus);
      if (started.analysisStatus === "completed") {
        applyStatus(await getProjectStatus(projectId));
        setComparisonsStarted(true);
        goTo("/compare");
      } else {
        goTo("/analysis");
      }
    } catch (reason) {
      setBriefError(reason instanceof Error ? reason.message : "The analysis could not be started.");
    } finally {
      setBriefBusy(false);
    }
  }

  async function analyzeGallery() {
    if (!projectId || !briefSaved) return;
    setBusy(true);
    setError(null);
    try {
      const result = await startAnalysis(projectId);
      setAnalysisStatus(result.analysisStatus);
      goTo("/analysis");
      if (result.analysisStatus === "completed") {
        applyStatus(await getProjectStatus(projectId));
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Analysis could not be started.");
    } finally {
      setBusy(false);
    }
  }

  const remaining = Math.max(galleryCapacity - acceptedCount, 0);
  const savedTarget = briefSaved && /^\d+$/.test(target) ? Number(target) : null;
  const belowMinimum = acceptedCount < minGallerySize;
  const maxTarget = Math.max(acceptedCount - 1, 1);
  const briefLength = characterCount(prompt.trim());

  async function loadRecentProjects() {
    setRecentError(null);
    try {
      setRecentProjects(await listProjects());
    } catch (reason) {
      setRecentError(reason instanceof Error ? reason.message : "Earlier culls could not be loaded.");
    }
  }

  function reopenProject(id: string) {
    if (sampleImportInProgress.current) return;
    resetWorkspace();
    window.localStorage.setItem(projectStorageKey, id);
    projectToRestore.current = id;
    setProjectId(id);
  }

  async function removeProject(item: ProjectSummary) {
    if (sampleImportInProgress.current) return;
    const label = item.prompt?.trim() ? `"${item.prompt.trim()}"` : "this cull";
    if (!window.confirm(`Delete ${label} and its ${item.acceptedCount} imported photos? This cannot be undone. Your original files are not affected.`)) {
      return;
    }
    setRecentError(null);
    try {
      await deleteProject(item.projectId);
      setRecentProjects((current) => current?.filter((entry) => entry.projectId !== item.projectId) ?? null);
    } catch (reason) {
      setRecentError(reason instanceof Error ? reason.message : "The cull could not be deleted.");
    }
  }

  function startNewCull() {
    // Earlier projects are kept on disk and listed under "Recent culls"; nothing is deleted.
    resetWorkspace();
    window.localStorage.removeItem(projectStorageKey);
    projectToRestore.current = null;
    setProjectId(null);
    setRecentProjects(null);
    setSamplesOpen(false);
    goTo("/");
  }

  function resetWorkspace() {
    setSelectedFiles([]);
    setSelectionNotice(null);
    setAcceptedCount(0);
    setFailures([]);
    setBatchSummary(null);
    setBusy(false);
    setError(null);
    setPrompt("");
    setTarget("");
    setBriefBusy(false);
    setBriefError(null);
    setBriefSaved(false);
    setAnalysisStatus("idle");
    setAnalysisCompleted(0);
    setAnalysisFailures([]);
    setAnalysisModel(null);
    setComparisonsStarted(false);
    setComparisonProgress(null);
    setProposal(null);
    setPhotos([]);
  }

  return (
    <main className="shell">
      {automaticStatus && (
        <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
          {automaticStatus}
        </p>
      )}
      <header className={activePath === "/" ? "hero" : "hero workspace-hero"}>
        <div className="topbar">
          <div className="brand-lockup">
            <span className="brand-mark" aria-hidden="true">S</span>
            <span>SelectIQ <small>Alpha</small></span>
          </div>
          <div className="topbar-actions">
            <span className="privacy-status"><i aria-hidden="true" />{servedBySharedServer ? "Private to this browser" : "Private local workspace"}</span>
            <button className="new-cull" type="button" onClick={startNewCull} disabled={importingSample !== null}>
              Start new cull
            </button>
          </div>
        </div>
        {activePath === "/" ? <div className="hero-copy">
          <p className="eyebrow">AI-assisted photo curation</p>
          <h1>Turn a full shoot into a focused story.</h1>
          <p className="lede">
            Import your gallery, describe the moments that matter, and shape a final selection
            with transparent AI guidance and your own choices.
          </p>
          <div className="hero-notes" aria-label="Workspace details">
            <span>JPEG workflow</span>
            <span>{minGallerySize}–{galleryCapacity} photos per cull</span>
            <span>Originals stay untouched</span>
          </div>
        </div> : (
          <div className="workspace-title">
            <p className="eyebrow">SelectIQ workspace</p>
            <h1>{pageTitle(activePath)}</h1>
            <p>{pageDescription(activePath)}</p>
          </div>
        )}
        {activePath !== "/" && (
          <div className="workspace-stats">
            <span aria-label={`${acceptedCount} photos accepted`}><strong>{acceptedCount}</strong> photos</span>
            <span>{remaining} spaces remaining</span>
            <span>{briefSaved ? `Target ${savedTarget}` : "Direction not saved"}</span>
          </div>
        )}
      </header>

      <WorkflowNav
        activePath={activePath}
        acceptedCount={acceptedCount}
        briefSaved={briefSaved}
        analysisStatus={analysisStatus}
        proposalReady={proposal !== null}
        onNavigate={goTo}
      />

      <div className="workflow-overview"><GuidedSteps
        acceptedCount={acceptedCount}
        minGallerySize={minGallerySize}
        maxGallerySize={galleryCapacity}
        savedTarget={savedTarget}
        analysisStatus={analysisStatus}
        comparisons={comparisonProgress}
        proposal={proposal && { selected: proposal.selectedCount, target: proposal.targetCount }}
      /></div>

      {activePath === "/" && <section className="upload-card gallery-workspace" aria-labelledby="upload-title">
        <div className="card-heading">
          <div>
            <p className="section-kicker">01 · Import</p>
            <h2 id="upload-title">Choose photographs</h2>
            <p>Start with the full story. You can add individual files or an entire folder.</p>
          </div>
          <div
            className="count"
            aria-live="polite"
            aria-label={`${acceptedCount} photos accepted`}
          >
            <strong>{acceptedCount}</strong>
            <span>photos accepted</span>
          </div>
        </div>

        <aside className="privacy-notice" role="note" aria-labelledby="privacy-title">
          <h3 id="privacy-title">Where your photos go</h3>
          <p>
            Your photos are stored on the SelectIQ server running this demo until you delete the cull.
            To interpret your brief, low-resolution contact sheets of the gallery, labeled P01, P02…,
            are sent to Groq. Original files are never sent.
          </p>
        </aside>

        <div className="pickers">
          <label className="picker">
            <span aria-hidden="true">＋</span> Choose files
            <input
              aria-label="Choose files"
              type="file"
              accept=".jpg,.jpeg,image/jpeg"
              multiple
              onChange={chooseFiles}
              disabled={busy || remaining === 0}
            />
          </label>
          <label className="picker secondary">
            <span aria-hidden="true">▣</span> Choose folder
            <input
              aria-label="Choose folder"
              ref={enableFolderPicking}
              type="file"
              accept=".jpg,.jpeg,image/jpeg"
              multiple
              onChange={chooseFiles}
              disabled={busy || remaining === 0}
            />
          </label>
        </div>

        <div className="sample-picker">
          <button
            className="picker secondary"
            type="button"
            onClick={() => void toggleSamplePicker()}
            disabled={busy || samplesLoading || samples?.length === 0}
            aria-expanded={samplesOpen}
            aria-controls="sample-gallery-choices"
          >
            Try a sample gallery
          </button>
          <div id="sample-gallery-choices" hidden={!samplesOpen}>
            {samplesLoading && <p role="status">Loading sample galleries…</p>}
            {samples?.length === 0 && <p role="status">Sample galleries are unavailable.</p>}
            {sampleError && <p className="error" role="alert">{sampleError}</p>}
            {samples && samples.length > 0 && (
              <ul className="sample-options">
                {samples.map((sample) => (
                  <li key={sample.id}>
                    <button
                      className="picker secondary sample-option"
                      type="button"
                      disabled={busy}
                      onClick={() => void importSample(sample)}
                    >
                      <strong>{sample.name}</strong>
                      <span>{sample.photoCount} photos · Suggested target {sample.target}</span>
                      {sample.photoCount >= 200 && <small>Analysis takes longer for this gallery.</small>}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {importingSample !== null && <p role="status">Importing sample photos…</p>}
          </div>
        </div>
        <PhotoGallery projectId={projectId} photos={photos} pendingFiles={selectedFiles} />

        {selectionNotice && <p className="hint" role="status">{selectionNotice}</p>}

        <div className="selection" aria-live="polite">
          <span>{selectedFiles.length} files selected</span>
          <span className="capacity-detail">
            <span>{remaining} spaces remaining</span>
            <small>JPG/JPEG · 25 MB max</small>
          </span>
        </div>

        <button
          className="submit"
          type="button"
          onClick={submitGallery}
          disabled={busy || selectedFiles.length === 0 || remaining === 0}
        >
          {busy ? "Importing…" : "Import selected photographs"}
        </button>

        {batchSummary && <p className="success">{batchSummary}</p>}
        {error && <p className="error" role="alert">{error}</p>}

        <details
          className="recent-projects"
          onToggle={(event) => {
            if ((event.currentTarget as HTMLDetailsElement).open) void loadRecentProjects();
          }}
        >
          <summary>Recent culls</summary>
          <p className="hint">Starting a new cull keeps earlier projects. Reopen one to continue.</p>
          {recentError && <p className="error" role="alert">{recentError}</p>}
          {recentProjects !== null && (
            <RecentProjects
              projects={recentProjects.filter(
                (item) => item.acceptedCount > 0 && item.projectId !== projectId,
              )}
              onReopen={reopenProject}
              onDelete={removeProject}
            />
          )}
        </details>
      </section>}

      {failures.length > 0 && (
        <section className="failures" aria-labelledby="failures-title">
          <details>
            <summary>
              <span className="failure-summary-copy">
                <span className="failure-icon" aria-hidden="true">!</span>
                <span>
                  <h2 id="failures-title">Files that need attention</h2>
                  <small>{failures.length} {failures.length === 1 ? "file was" : "files were"} not imported</small>
                </span>
              </span>
              <span className="disclosure-label" aria-hidden="true">View details</span>
            </summary>
            <ul>
              {failures.map((failure, index) => (
                <li key={`${failure.filename}-${failure.code}-${index}`}>
                  <strong>{failure.filename}</strong>
                  <span>{failure.message}</span>
                </li>
              ))}
            </ul>
          </details>
        </section>
      )}
      {batchSummary && activePath !== "/" && <p className="success">{batchSummary}</p>}

      {acceptedCount > 0 && (
        <>
          {activePath === "/direction" && <section className="ready" aria-live="polite">
            <span aria-hidden="true">✓</span>
            <div>
              <strong>Gallery upload complete.</strong>
              <p>
                {belowMinimum
                  ? `Add ${minGallerySize - acceptedCount} more to reach the ${minGallerySize}-photo minimum.`
                  : "Add more photographs, or describe your story below and start the cull."}
              </p>
            </div>
          </section>}

          {activePath === "/direction" && <div className="split-workspace"><section className="brief-card" aria-labelledby="brief-title">
            <p className="section-kicker">02 · Direction</p>
            <h2 id="brief-title">Describe your creative intent</h2>
            <p className="brief-help">
              Tell SelectIQ which story, mood, subjects, and moments should shape the collection.
            </p>
            <label className="field">
              <span>Creative brief</span>
              <textarea
                aria-describedby="brief-length"
                value={prompt}
                onChange={(event) => {
                  setPrompt(event.target.value);
                  setBriefSaved(false);
                  setAnalysisStatus("idle");
                }}
                disabled={briefBusy}
                rows={5}
              />
            </label>
            <small
              id="brief-length"
              className={briefLength > maxBriefLength ? "brief-length over" : "brief-length"}
            >
              {briefLength} / {maxBriefLength} characters
            </small>
            <div className="field target-field">
              <label htmlFor="target-count">Target number of photographs</label>
              <input
                id="target-count"
                type="number"
                min="1"
                max={maxTarget}
                step="1"
                value={target}
                onChange={(event) => {
                  setTarget(event.target.value);
                  setBriefSaved(false);
                }}
                disabled={briefBusy}
              />
              <small>Choose between 1 and {maxTarget}.</small>
            </div>
            {belowMinimum && (
              <p className="hint" role="status">
                Add at least {minGallerySize - acceptedCount} more{" "}
                {minGallerySize - acceptedCount === 1 ? "photograph" : "photographs"} to continue.
                A cull needs at least {minGallerySize}.
              </p>
            )}
            <button
              className="submit"
              type="button"
              onClick={submitPromptAndTarget}
              disabled={briefBusy || belowMinimum}
            >
              {briefBusy ? "Starting…" : "Start cull"}
            </button>
            {briefError && <p className="error" role="alert">{briefError}</p>}
          </section><aside className="visual-rail"><p className="section-kicker">Your contact sheet</p><PhotoGallery projectId={projectId} photos={photos} compact /></aside></div>}

          {["/direction", "/analysis"].includes(activePath) && <section className="analysis-card" aria-live="polite">
            <div>
              <p className="section-kicker">03 · Analyze</p>
              <h2>AI feature analysis</h2>
              {analysisStatus === "idle" && (
                <p>Analysis starts when you start the cull.</p>
              )}
              {["queued", "running"].includes(analysisStatus) && (
                <p>{analysisCompleted} of {acceptedCount} photographs analyzed…</p>
              )}
              {analysisStatus === "completed" && (
                <p>
                  <strong>Your gallery is ready for the next step.</strong>
                  {analysisModel ? ` ${analysisModel} completed the analysis.` : ""}
                </p>
              )}
              {["partial_failure", "failed"].includes(analysisStatus) && (
                <p className="error" role="alert">
                  Analysis failed for {analysisFailures.length} photograph(s). Review the details
                  and retry.
                </p>
              )}
            </div>
            {["partial_failure", "failed"].includes(analysisStatus) && (
              <button
                className="submit"
                type="button"
                onClick={analyzeGallery}
                disabled={busy || !briefSaved}
              >
                Retry analysis
              </button>
            )}
            {analysisFailures.length > 0 && (
              <ul className="analysis-failures">
                {analysisFailures.map((failure) => (
                  <li key={failure.photoId}>
                    <strong>{failure.originalFilename}</strong>
                    <span>{failure.message}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>}

          {projectId && activePath === "/analysis" && ["queued", "running"].includes(analysisStatus) && (
            <section className="analysis-visual" aria-label="Live photo analysis">
              <PhotoGallery projectId={projectId} photos={photos} compact />
              <InterpretationPanel
                projectId={projectId}
                target={Number(target) || null}
                compact
                analysisActive
              />
            </section>
          )}

          {projectId && analysisStatus === "completed" && (
            <>
              {activePath === "/analysis" && <InterpretationPanel projectId={projectId} target={Number(target) || null} />}
              {activePath === "/analysis" ? (
                <section className="analysis-card">
                  <p className="section-kicker">04 · Refine</p>
                  <h2>Pairwise feedback</h2>
                  <p>Choose between photographs to teach SelectIQ your preferences.</p>
                  <button
                    className="submit"
                    type="button"
                    onClick={() => { setComparisonsStarted(true); goTo("/compare"); }}
                  >
                    Continue to comparisons
                  </button>
                </section>
              ) : activePath === "/compare" ? (
                <>
                  <InterpretationPanel projectId={projectId} target={Number(target) || null} compact />
                  <ComparisonPage
                    projectId={projectId}
                    onProgress={handleComparisonProgress}
                  />
                </>
              ) : null}
              {savedTarget !== null && ["/review", "/export"].includes(activePath) && (
                <ProposalPanel
                  projectId={projectId}
                  savedTarget={savedTarget}
                  onProposal={setProposal}
                  comparisonsCompleted={comparisonProgress?.completed}
                />
              )}
              {activePath === "/export" && proposal && (
                <>
                  <section className="completion-card">
                    <span aria-hidden="true">✓</span>
                    <div><p className="section-kicker">Cull complete</p><h2>Your focused story is ready.</h2><p>Export the current selection above or begin another project.</p></div>
                  </section>
                  <FeedbackForm projectId={projectId} />
                </>
              )}
            </>
          )}
        </>
      )}
    </main>
  );
}

const knownPaths = new Set(["/", "/direction", "/analysis", "/compare", "/review", "/export"]);

function normalizePath(path: string): string {
  const clean = path.length > 1 ? path.replace(/\/$/, "") : path;
  return knownPaths.has(clean) ? clean : "/";
}

function pageTitle(path: string): string {
  return ({
    "/direction": "Shape the creative direction.",
    "/analysis": "See what the AI sees.",
    "/compare": "Choose with your eye.",
    "/review": "Refine the final gallery.",
    "/export": "Finish the story.",
  } as Record<string, string>)[path] ?? "Build a focused story.";
}

function pageDescription(path: string): string {
  return ({
    "/direction": "Set the mood, subjects, moments, and final collection size.",
    "/analysis": "Follow the gallery analysis and inspect the signals shaping your selection.",
    "/compare": "A few visual choices teach SelectIQ what feels strongest to you.",
    "/review": "View the proposal as a contact sheet, remove distractions, and restore any image.",
    "/export": "Review the final count and export filenames for your editing workflow.",
  } as Record<string, string>)[path] ?? "";
}

type WorkflowNavProps = {
  activePath: string;
  acceptedCount: number;
  briefSaved: boolean;
  analysisStatus: AnalysisStatus;
  proposalReady: boolean;
  onNavigate: (path: string) => void;
};

function WorkflowNav({ activePath, acceptedCount, briefSaved, analysisStatus, proposalReady, onNavigate }: WorkflowNavProps) {
  const items = [
    { path: "/", label: "Gallery", eyebrow: "01", enabled: true },
    { path: "/direction", label: "Direction", eyebrow: "02", enabled: acceptedCount > 0 },
    { path: "/analysis", label: "Analysis", eyebrow: "03", enabled: briefSaved },
    { path: "/compare", label: "Compare", eyebrow: "04", enabled: analysisStatus === "completed" },
    { path: "/review", label: "Review", eyebrow: "05", enabled: analysisStatus === "completed" },
    { path: "/export", label: "Export", eyebrow: "06", enabled: proposalReady },
  ];
  return (
    <nav className="workflow-nav" aria-label="Cull workflow">
      {items.map((item) => (
        <button
          key={item.path}
          type="button"
          className={activePath === item.path ? "active" : ""}
          disabled={!item.enabled}
          aria-current={activePath === item.path ? "page" : undefined}
          onClick={() => onNavigate(item.path)}
        >
          <span>{item.eyebrow}</span>{item.label}
        </button>
      ))}
    </nav>
  );
}

function RecentProjects({
  projects,
  onReopen,
  onDelete,
}: {
  projects: ProjectSummary[];
  onReopen: (projectId: string) => void;
  onDelete: (project: ProjectSummary) => void;
}) {
  if (projects.length === 0) return <p className="hint">No earlier culls with photographs yet.</p>;
  return (
    <ul className="recent-list" aria-label="Recent culls">
      {projects.map((item) => (
        <li key={item.projectId}>
          <span>
            <strong>{item.prompt?.trim() || "No brief yet"}</strong>
            <small>
              {item.acceptedCount} photos
              {item.target !== null ? ` · target ${item.target}` : ""}
              {item.createdAt ? ` · ${new Date(item.createdAt).toLocaleString()}` : ""}
            </small>
          </span>
          <span className="recent-actions">
            <button type="button" onClick={() => onReopen(item.projectId)}>
              Reopen
            </button>
            <button
              type="button"
              className="danger"
              onClick={() => onDelete(item)}
              aria-label={`Delete ${item.prompt?.trim() || "untitled cull"}`}
            >
              Delete
            </button>
          </span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Turn an input into a folder picker every time it mounts. The import panel unmounts when the
 * photographer leaves the Gallery step, so a one-time setup lost folder mode on return.
 */
function enableFolderPicking(input: HTMLInputElement | null) {
  if (input) input.webkitdirectory = true;
}
