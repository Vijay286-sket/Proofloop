"use client";

import React, { useState } from "react";
import { ModelNote, useModel } from "@/components/ModelNote";
import {
  Button,
  Empty,
  Field,
  INPUT,
  JsonBlock,
  Loading,
  Note,
  PageHeader,
  RowLink,
} from "@/components/ui";
import { Environment, Json, Page, Test } from "@/lib/api";
import { messageOf, useApi } from "@/lib/data";
import { useSession } from "@/lib/session";
import { slugify } from "@/lib/text";

interface Draft {
  name: string;
  description: string;
  version: Json;
}

interface Drafts {
  drafts: Draft[];
  rejected: Array<{ name: string; reason: string }>;
}

function DraftCard({ draft }: { draft: Draft }) {
  const { request } = useSession();
  const [saved, setSaved] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const test = await request<Test>("/scenarios", {
        method: "POST",
        body: {
          slug: slugify(draft.name),
          name: draft.name,
          category: "general",
          description: draft.description || null,
        },
      });
      await request(`/scenarios/${test.id}/versions`, { method: "POST", body: draft.version });
      setSaved(test.id);
    } catch (err) {
      setError(messageOf(err));
    }
    setSaving(false);
  };

  return (
    <div className="rounded-md border border-line p-4">
      <p className="font-medium">{draft.name}</p>
      <p className="text-muted">{draft.description}</p>
      <details className="my-2">
        <summary className="text-muted">Read the whole test before you save it</summary>
        <JsonBlock value={draft.version} />
      </details>
      {error && <Note tone="bad">{error}</Note>}
      {saved ? (
        <RowLink href={`/tests/${saved}`}>Saved. Open the test</RowLink>
      ) : (
        <Button disabled={saving} onClick={() => void save()}>
          {saving ? "Saving…" : "Save as test"}
        </Button>
      )}
    </div>
  );
}

export default function SuggestPage() {
  const { request, canEdit } = useSession();
  const model = useModel();
  const environments = useApi<Page<Environment>>("/environments?limit=100");
  const [environment, setEnvironment] = useState("");
  const [instructions, setInstructions] = useState("");
  const [count, setCount] = useState(3);
  const [result, setResult] = useState<Drafts | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!environments.data) return <Loading of={[environments]} />;
  const options = environments.data.items.flatMap((e) => {
    const newest = [...e.versions].sort((a, b) => b.version_number - a.version_number)[0];
    return newest ? [{ id: newest.id, label: `${e.name} v${newest.version_number}` }] : [];
  });

  const suggest = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const report = await request<{ content: Drafts }>("/test-drafts", {
        method: "POST",
        body: {
          environment_version_id: environment || options[0].id,
          instructions,
          count,
        },
      });
      setResult(report.content);
    } catch (err) {
      setError(messageOf(err));
    }
    setBusy(false);
  };

  return (
    <>
      <PageHeader
        title="Suggest tests"
        parent={{ href: "/tests", text: "Tests" }}
        about="A model drafts tests from your instructions and documents. Nothing is saved until you save it."
      />
      <ModelNote />
      {options.length === 0 || !canEdit ? (
        <Empty title={canEdit ? "Add an environment first" : "You cannot add tests"} />
      ) : (
        <form onSubmit={suggest} className="mb-8 max-w-2xl space-y-4">
          <Field label="Environment">
            <select className={INPUT} value={environment} onChange={(e) => setEnvironment(e.target.value)}>
              {options.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="What should the tests try?">
            <textarea
              className={`${INPUT} min-h-24`}
              required
              minLength={3}
              maxLength={2000}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
          </Field>
          <Field label="How many">
            <input
              type="number"
              min={1}
              max={10}
              className={INPUT}
              value={count}
              onChange={(e) => setCount(Number(e.target.value))}
            />
          </Field>
          {error && <Note tone="bad">{error}</Note>}
          <Button main type="submit" disabled={busy || model.data?.configured !== true}>
            {busy ? "Drafting…" : "Suggest"}
          </Button>
        </form>
      )}
      {result && (
        <div className="max-w-3xl space-y-3">
          {result.drafts.length === 0 && <Empty title="No usable draft. Try other instructions." />}
          {result.drafts.map((d, i) => (
            <DraftCard key={`${d.name}-${i}`} draft={d} />
          ))}
          {result.rejected.length > 0 && (
            <Note tone="warn">
              {result.rejected.map((r) => `Dropped "${r.name}": ${r.reason}`).join("\n")}
            </Note>
          )}
        </div>
      )}
    </>
  );
}
