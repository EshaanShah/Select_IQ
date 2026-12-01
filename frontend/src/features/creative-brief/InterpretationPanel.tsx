import { useEffect, useState } from "react";

import { getInterpretation, startInterpretation } from "../../shared/api/client";
import type { Interpretation } from "../../shared/types";

type Props = {
  projectId: string;
  target: number | null;
  /** Show only the live state badge used during the automatic cull flow. */
  compact?: boolean;
  /**
   * B-23c: the gallery analysis is still running. The AI reading runs at its end, so the panel
   * keeps checking and does not offer to start it by hand.
   */
  analysisActive?: boolean;
};

const pollMs = 1000;

export function InterpretationPanel({ projectId, target, compact = false, analysisActive = false }: Props) {
  const [interpretation, setInterpretation] = useState<Interpretation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const load = () => {
      getInterpretation(projectId)
        .then((result) => {
          if (cancelled) return;
          setInterpretation(result);
          setError(null);
          const waiting = result.status === "not_started" && analysisActive;
          if (result.status === "running" || waiting) timer = window.setTimeout(load, pollMs);
        })
        .catch((reason) => {
          if (!cancelled) {
            setError(reason instanceof Error ? reason.message : "Interpretation could not load.");
          }
        });
    };
    load();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [projectId, refresh, analysisActive]);

  async function interpret() {
    setBusy(true);
    setError(null);
    try {
      await startInterpretation(projectId);
      setRefresh((value) => value + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Interpretation could not start.");
    } finally {
      setBusy(false);
    }
  }

  if (!interpretation) {
    return error ? (
      <section className="interpretation-card">
        <p className="section-kicker">AI reading</p>
        <h2>AI brief interpretation</h2>
        <p className="error" role="alert">{error}</p>
      </section>
    ) : null;
  }

  const { status } = interpretation;
  const batchesTotal = interpretation.reviewBatchesTotal ?? 0;
  const batchesCompleted = interpretation.reviewBatchesCompleted ?? 0;
  const batchesFailed = interpretation.reviewBatchesFailed ?? 0;
  const waitSeconds = interpretation.rateLimitWaitSeconds ?? null;
  const currentBatch = Math.min(batchesCompleted + batchesFailed + 1, batchesTotal);
  const failedBatches = (interpretation.reviewBatches ?? []).filter((batch) => batch.status === "failed");
  const showsRubric = status === "completed" || status === "partial";
  const guided = interpretation.rankingBasis === "guided";
  const shown = interpretation.ranking.slice(0, target ?? 5);
  const listLabel = `Top ${shown.length} by ${guided ? "AI guidance" : "basic relevance"}`;
  const modelLabel =
    interpretation.model && interpretation.provider
      ? `${interpretation.model} via ${interpretation.provider}`
      : null;

  if (compact) {
    const completedSteps = batchesCompleted + batchesFailed;
    return (
      <section className={`interpretation-status ${status}`} aria-live="polite" aria-atomic="true">
        <span className="interpretation-status-dot" aria-hidden="true" />
        <div>
          <strong>
            {status === "completed" && "AI guidance ready"}
            {status === "partial" && "AI guidance partially available"}
            {status === "failed" && "Using basic relevance"}
            {status === "running" && waitSeconds !== null && `Waiting for Groq (about ${waitSeconds} s)`}
            {status === "running" && waitSeconds === null && "AI is reading the gallery"}
            {status === "not_started" && "AI reading follows photo analysis"}
          </strong>
          {status === "running" && batchesTotal > 0 && (
            <small>Photo batch {currentBatch} of {batchesTotal}</small>
          )}
          {status === "partial" && (
            <small>{batchesCompleted} of {batchesTotal} photo batches reviewed; basic relevance covers the rest.</small>
          )}
          {status === "failed" && <small>AI interpretation unavailable; the cull can continue safely.</small>}
          {status === "running" && batchesTotal > 0 && (
            <div
              className="batch-progress"
              role="progressbar"
              aria-label="AI review batches"
              aria-valuemin={0}
              aria-valuemax={batchesTotal}
              aria-valuenow={completedSteps}
            >
              <span style={{ width: `${(completedSteps / batchesTotal) * 100}%` }} />
            </div>
          )}
        </div>
        {status === "partial" && (
          <button type="button" onClick={interpret} disabled={busy}>
            Retry failed {batchesFailed === 1 ? "batch" : "batches"}
          </button>
        )}
        {status === "failed" && (
          <button type="button" onClick={interpret} disabled={busy}>Retry AI reading</button>
        )}
      </section>
    );
  }

  return (
    <section className="interpretation-card" aria-live="polite">
      <div>
        <p className="section-kicker">AI reading</p>
        <h2>AI brief interpretation</h2>
        {status === "running" && batchesTotal === 0 && (
          <p>
            {waitSeconds !== null
              ? `Waiting for Groq's rate limit (about ${waitSeconds} s)…`
              : "Interpreting your brief against the gallery…"}
          </p>
        )}
        {status === "running" && batchesTotal > 0 && (
          <>
            <p>
              {waitSeconds !== null
                ? `Waiting for Groq's rate limit (about ${waitSeconds} s) before photo batch ${currentBatch} of ${batchesTotal}…`
                : `Groq is reviewing photo batch ${currentBatch} of ${batchesTotal}…`}
            </p>
            <div
              className="batch-progress"
              role="progressbar"
              aria-label="AI review batches"
              aria-valuemin={0}
              aria-valuemax={batchesTotal}
              aria-valuenow={batchesCompleted + batchesFailed}
            >
              <span style={{ width: `${((batchesCompleted + batchesFailed) / batchesTotal) * 100}%` }} />
            </div>
          </>
        )}
        {status === "not_started" && (
          <p>
            {analysisActive
              ? "The AI reading starts when the photo analysis finishes."
              : "The generative model has not interpreted this brief yet."}
          </p>
        )}
        {status === "completed" && (
          <>
            <p className="interpretation-summary">{interpretation.summary}</p>
            {modelLabel && <p className="interpretation-meta">Interpreted by {modelLabel}.</p>}
            {batchesTotal > 0 && (
              <p className="interpretation-meta">
                Reviewed in {batchesTotal} batches against one shared rubric.
              </p>
            )}
          </>
        )}
        {status === "partial" && (
          <>
            <p className="interpretation-summary">{interpretation.summary}</p>
            <div className="degraded" role="alert">
              <strong>
                AI review incomplete: Groq reviewed {batchesCompleted} of {batchesTotal} photo
                batches.
              </strong>{" "}
              Per-photo notes are withheld until every batch succeeds; the shared rubric still
              guides the ranking of every photo.
              <ul className="failed-batches">
                {failedBatches.map((batch) => (
                  <li key={batch.index}>
                    Batch {batch.index + 1} ({batch.photoCount} photos): {batch.errorMessage}
                  </li>
                ))}
              </ul>
            </div>
          </>
        )}
        {status === "failed" && (
          <p className="degraded" role="alert">
            <strong>AI interpretation unavailable — using basic relevance.</strong>{" "}
            {interpretation.errorMessage}
          </p>
        )}
        {error && <p className="error" role="alert">{error}</p>}
      </div>

      {showsRubric && (
        <div className="descriptor-groups">
          <DescriptorList title="Favor" items={interpretation.positiveDescriptors} tone="favor" />
          <DescriptorList title="Avoid" items={interpretation.negativeDescriptors} tone="avoid" />
        </div>
      )}

      {status === "completed" && interpretation.photoNotes.length > 0 && (
        <div>
          <h3>Model notes on specific photographs</h3>
          <ul className="photo-notes">
            {interpretation.photoNotes.map((note) => (
              <li key={note.photoId}>
                <span className={`note-effect ${note.effect}`}>{note.effect}</span>
                <strong>{note.originalFilename}</strong>
                <span>{note.reason}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {shown.length > 0 && status !== "running" && (
        <div>
          <h3>{listLabel}</h3>
          <ol className="ranking" aria-label={listLabel}>
            {shown.map((entry) => (
              <li key={entry.photoId}>
                <strong>{entry.originalFilename}</strong>
                <span className="scores">
                  {guided && entry.guidedScore !== null && `guided ${entry.guidedScore.toFixed(3)} · `}
                  {entry.briefRelevance !== null && `brief ${entry.briefRelevance.toFixed(3)}`}
                </span>
                {entry.explanation && <span className="explanation">{entry.explanation}</span>}
              </li>
            ))}
          </ol>
        </div>
      )}

      {status === "partial" && (
        <button className="submit" type="button" onClick={interpret} disabled={busy}>
          Retry {batchesFailed} failed {batchesFailed === 1 ? "batch" : "batches"}
        </button>
      )}

      {(status === "failed" || (status === "not_started" && !analysisActive)) && (
        <button className="submit" type="button" onClick={interpret} disabled={busy}>
          {status === "failed" ? "Retry AI interpretation" : "Interpret brief"}
        </button>
      )}
    </section>
  );
}

function DescriptorList({
  title,
  items,
  tone,
}: {
  title: string;
  items: string[];
  tone: "favor" | "avoid";
}) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3>{title}</h3>
      <ul className={`descriptors ${tone}`}>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}
