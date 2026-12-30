"use client";

import { useParams, useRouter } from "next/navigation";
import React, { useState } from "react";
import { Button, Empty, Field, INPUT, Loading, Note, PageHeader } from "@/components/ui";
import { messageOf, useAgents, useTests } from "@/lib/data";
import { useSession } from "@/lib/session";

const FORMATS = [
  ["proofloop", "ProofLoop JSON"],
  ["jsonl", "JSON Lines, one step per line"],
  ["otlp", "OpenTelemetry (OTLP JSON)"],
  ["openinference", "OpenInference"],
];

export default function UploadPage() {
  const { id } = useParams<{ id: string }>();
  const { request, canEdit } = useSession();
  const router = useRouter();
  const agents = useAgents();
  const tests = useTests();
  const [version, setVersion] = useState("");
  const [test, setTest] = useState("");
  const [format, setFormat] = useState("proofloop");
  const [content, setContent] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!agents.data || !tests.data) return <Loading of={[agents, tests]} />;
  const agent = agents.data.find((a) => a.id === id);
  if (!agent || !canEdit) return <Empty title="You cannot upload for this agent" />;
  const versions = agent.versions.filter((v) => v.adapter_type === "trace");
  const usable = tests.data.filter((t) => t.versions.length > 0);

  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const made = await request<{ run_id: string }>("/traces", {
        method: "POST",
        body: {
          agent_version_id: version || versions[0]?.id,
          scenario_version_id: test || usable[0]?.versions[0].id,
          format,
          content,
        },
      });
      router.push(`/trials/${made.run_id}`);
    } catch (err) {
      setError(messageOf(err));
      setSaving(false);
    }
  };

  return (
    <>
      <PageHeader
        title="Upload a recording"
        parent={{ href: `/agents/${id}`, text: agent.name }}
        about="The recording is judged by the rules of the test you pick."
      />
      {versions.length === 0 || usable.length === 0 ? (
        <Empty title={versions.length === 0 ? "No version takes recordings" : "Add a test first"}>
          {versions.length === 0 && "Add a version connected by recordings."}
        </Empty>
      ) : (
        <form onSubmit={send} className="max-w-2xl space-y-4">
          <Field label="Version">
            <select className={INPUT} value={version} onChange={(e) => setVersion(e.target.value)}>
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.version_label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Test">
            <select className={INPUT} value={test} onChange={(e) => setTest(e.target.value)}>
              {usable.map((t) => (
                <option key={t.id} value={t.versions[0].id}>
                  {t.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Format">
            <select className={INPUT} value={format} onChange={(e) => setFormat(e.target.value)}>
              {FORMATS.map(([key, words]) => (
                <option key={key} value={key}>
                  {words}
                </option>
              ))}
            </select>
          </Field>
          <Field label="File">
            <input
              type="file"
              accept=".json,.jsonl,.txt"
              className={INPUT}
              onChange={(e) => void e.target.files?.[0]?.text().then(setContent)}
            />
          </Field>
          <Field label="Or paste it">
            <textarea
              className={`${INPUT} min-h-48 font-mono text-[13px]`}
              required
              value={content}
              onChange={(e) => setContent(e.target.value)}
            />
          </Field>
          {error && <Note tone="bad">{error}</Note>}
          <Button main type="submit" disabled={saving}>
            {saving ? "Judging…" : "Upload"}
          </Button>
        </form>
      )}
    </>
  );
}
