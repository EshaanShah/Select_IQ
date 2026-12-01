import { useEffect, useState } from "react";

import {
  downloadExport,
  generateProposal,
  getProposal,
  removeFromSelection,
  restoreToSelection,
} from "../../shared/api/client";
import type { Proposal, ProposalProvenance, ProvenanceKind } from "../../shared/types";
import { ReviewGrid } from "./ReviewGrid";

type ProposalPanelProps = {
  projectId: string;
  savedTarget: number | null;
  onProposal?: (proposal: Proposal) => void;
  /** Comparison choices made so far; a proposal made with fewer is remade automatically. */
  comparisonsCompleted?: number;
};

// B-23c (#58): the proposal is made automatically when the review opens. A button appears
// only when the visitor is needed: to retry a failure, or after changing the target.
export function ProposalPanel({ projectId, savedTarget, onProposal, comparisonsCompleted }: ProposalPanelProps) {
  const [proposal, setProposal] = useState<Proposal | null>(null);

  useEffect(() => {
    if (proposal && onProposal) onProposal(proposal);
  }, [proposal, onProposal]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [pendingPhotoId, setPendingPhotoId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportMessage, setExportMessage] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [generateFailed, setGenerateFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void loadOrGenerate(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [projectId, comparisonsCompleted, savedTarget]);

  async function loadOrGenerate(cancelled: () => boolean = () => false) {
    setLoading(true);
    setError(null);
    setGenerateFailed(false);
    try {
      const existing = await getProposal(projectId);
      if (cancelled()) return;
      if (existing) setProposal(existing);
      const stale =
        existing !== null &&
        comparisonsCompleted !== undefined &&
        existing.provenance.comparisonsUsed < comparisonsCompleted;
      if ((existing === null || stale) && savedTarget !== null) await generate(cancelled);
    } catch (reason) {
      if (cancelled()) return;
      setGenerateFailed(true);
      setError(messageFrom(reason, "The saved proposal could not be loaded."));
    } finally {
      if (!cancelled()) setLoading(false);
    }
  }

  async function generate(cancelled: () => boolean = () => false) {
    setBusy(true);
    setError(null);
    setGenerateFailed(false);
    try {
      const generated = await generateProposal(projectId);
      if (!cancelled()) setProposal(generated);
    } catch (reason) {
      if (cancelled()) return;
      setGenerateFailed(true);
      setError(messageFrom(reason, "The proposal could not be generated."));
    } finally {
      if (!cancelled()) setBusy(false);
    }
  }

  async function exportSelection() {
    setExporting(true);
    setExportError(null);
    setExportMessage(null);
    try {
      const filename = await downloadExport(projectId);
      setExportMessage(`Saved ${filename} to your downloads.`);
    } catch (reason) {
      setExportError(messageFrom(reason, "The CSV could not be exported. Try again."));
    } finally {
      setExporting(false);
    }
  }

  async function review(photoId: string, action: typeof removeFromSelection) {
    setPendingPhotoId(photoId);
    setError(null);
    try {
      setProposal(await action(projectId, photoId));
    } catch (reason) {
      setError(messageFrom(reason, "The selection could not be updated."));
    } finally {
      setPendingPhotoId(null);
    }
  }

  return (
    <section className="upload-card proposal" aria-labelledby="proposal-title">
      <div className="card-heading">
        <div>
          <p className="section-kicker">05 · Review and export</p>
          <h2 id="proposal-title">Your proposal</h2>
          <p>SelectIQ ranks every accepted photograph and proposes exactly your target count.</p>
        </div>
      </div>

      <div className="target-row">
        <p className="target-summary" role="status">
          {savedTarget === null
            ? "Write your creative brief and target to get a proposal."
            : busy
              ? "Making your proposal…"
              : `Target: ${savedTarget} ${savedTarget === 1 ? "photograph" : "photographs"}, from your saved brief.`}
        </p>
        {generateFailed && (
          <button className="submit" type="button" onClick={() => void loadOrGenerate()} disabled={busy || loading}>
            Try again
          </button>
        )}
        {!generateFailed && proposal !== null && savedTarget !== null && proposal.targetCount !== savedTarget && (
          <button className="submit" type="button" onClick={() => void generate()} disabled={busy || loading}>
            {busy ? "Updating…" : "Update proposal"}
          </button>
        )}
      </div>
      {proposal !== null && savedTarget !== null && proposal.targetCount !== savedTarget && (
        <p className="hint">
          Your saved target is now {savedTarget}. Update the proposal to match it.
        </p>
      )}
      {error && <p className="error" role="alert">{error}</p>}

      {proposal && (
        <>
          <ProvenanceNote provenance={proposal.provenance} />
          {proposal.provenance.excludedPhotoCount > 0 && (
            <p className="hint">
              {proposal.provenance.excludedPhotoCount} photographs that failed analysis were not
              considered.
            </p>
          )}
          <div className="selection">
            <span>Proposal version {proposal.version}</span>
            <span>
              {proposal.selectedCount} of {proposal.targetCount} selected
            </span>
          </div>
          <ReviewGrid
            projectId={projectId}
            recommendations={proposal.recommendations}
            pendingPhotoId={pendingPhotoId}
            onRemove={(photoId) => review(photoId, removeFromSelection)}
            onRestore={(photoId) => review(photoId, restoreToSelection)}
          />
          <div className="export-row">
            <p>
              Removed photos are not replaced. The CSV lists each remaining photo's ID and original
              filename.
            </p>
            <button
              className="submit export"
              type="button"
              onClick={exportSelection}
              disabled={exporting}
            >
              {exporting
                ? "Exporting…"
                : `Export CSV (${proposal.selectedCount} ${proposal.selectedCount === 1 ? "photo" : "photos"})`}
            </button>
          </div>
          {exportMessage && <p className="success" role="status">{exportMessage}</p>}
          {exportError && <p className="error" role="alert">{exportError}</p>}
        </>
      )}
    </section>
  );
}

const provenanceHeadings: Record<ProvenanceKind, string> = {
  ai_informed: "AI-informed proposal",
  partial_ai: "Partially AI-informed",
  test_signals: "Test signals, not AI",
};

function ProvenanceNote({ provenance }: { provenance: ProposalProvenance }) {
  const choices = provenance.comparisonsUsed;
  return (
    <div role="note" className={`provenance ${provenance.kind}`}>
      <strong>{provenanceHeadings[provenance.kind]}</strong>
      <span>{provenance.label}</span>
      <small>
        Based on {choices} saved {choices === 1 ? "choice" : "choices"}.
      </small>
    </div>
  );
}

function messageFrom(reason: unknown, fallback: string): string {
  return reason instanceof Error ? reason.message : fallback;
}
