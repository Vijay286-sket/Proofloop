"use client";

import React, { useState } from "react";
import { useModel } from "@/components/ModelNote";
import { Button, Note, Section } from "@/components/ui";
import { messageOf } from "@/lib/data";
import { useSession } from "@/lib/session";

/** The written report of one run, to hand to people outside ProofLoop. */
export function BatchReport({ runId }: { runId: string }) {
  const { request, canEdit } = useSession();
  const model = useModel();
  const [markdown, setMarkdown] = useState<string | null>(null);
  const [summary, setSummary] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (err) {
      setError(messageOf(err));
    }
    setBusy(false);
  };
  const write = () =>
    act(async () => {
      const report = await request<{ markdown: string }>(`/trial-batches/${runId}/report`);
      setMarkdown(report.markdown);
    });
  const summarize = () =>
    act(async () => {
      const report = await request<{ content: { narrative: string } }>(
        `/trial-batches/${runId}/report/narrative`,
        { method: "POST" },
      );
      setSummary(report.content.narrative);
    });
  const download = () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([markdown ?? ""], { type: "text/markdown" }));
    link.download = `proofloop-run-${runId}.md`;
    link.click();
    URL.revokeObjectURL(link.href);
  };

  return (
    <Section title="Report" about="One part for the business, one for engineering.">
      {error && <Note tone="bad">{error}</Note>}
      {summary && (
        <Note>
          <span className="font-medium">Model summary: </span>
          {summary}
        </Note>
      )}
      {markdown && (
        <pre
          tabIndex={0}
          className="mb-3 max-h-96 overflow-auto rounded-md border border-line bg-subtle p-3 text-[13px] whitespace-pre-wrap"
        >
          {markdown}
        </pre>
      )}
      <div className="flex flex-wrap gap-2">
        {!markdown && (
          <Button disabled={busy} onClick={() => void write()}>
            Write report
          </Button>
        )}
        {markdown && <Button onClick={download}>Download</Button>}
        {canEdit && model.data?.configured && (
          <Button disabled={busy} onClick={() => void summarize()}>
            Summarize with the model
          </Button>
        )}
      </div>
    </Section>
  );
}
