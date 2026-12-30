"use client";

import React, { useState } from "react";
import { ModelNote } from "@/components/ModelNote";
import { Button, Empty, Field, INPUT, Loading, Note, PageHeader, Section, Table } from "@/components/ui";
import { messageOf, useApi } from "@/lib/data";
import { useSession } from "@/lib/session";
import { when } from "@/lib/text";

interface Document {
  id: string;
  title: string;
  kind: string;
  content: string;
  is_active: boolean;
  created_at: string;
}

interface Passage {
  document_id: string;
  title: string;
  text: string;
}

const KINDS = ["policy", "procedure", "regulation", "technical"];

function Search() {
  const [text, setText] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const found = useApi<Passage[]>(
    query === null ? null : `/knowledge/search?q=${encodeURIComponent(query)}`,
  );
  return (
    <Section title="Search" about="See which passages a model would be given.">
      <form
        className="flex max-w-xl gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setQuery(text);
        }}
      >
        <input
          aria-label="Search the documents"
          className={INPUT}
          required
          minLength={2}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <Button type="submit">Search</Button>
      </form>
      {query !== null && (
        <div className="mt-3 space-y-2">
          <Loading of={[found]} />
          {found.data?.length === 0 && <p className="text-muted">Nothing found.</p>}
          {found.data?.map((p, i) => (
            <div key={i} className="rounded-md border border-line p-3">
              <p className="font-medium">{p.title}</p>
              <p className="break-words whitespace-pre-line">{p.text}</p>
            </div>
          ))}
        </div>
      )}
    </Section>
  );
}

function Add({ done }: { done: () => void }) {
  const { request } = useSession();
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState(KINDS[0]);
  const [content, setContent] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await request("/knowledge", { method: "POST", body: { title, kind, content } });
      setTitle("");
      setContent("");
      done();
    } catch (err) {
      setError(messageOf(err));
    }
    setSaving(false);
  };

  return (
    <Section title="Add a document">
      <form onSubmit={add} className="max-w-2xl space-y-4">
        <Field label="Title">
          <input className={INPUT} required maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="Kind">
          <select className={INPUT} value={kind} onChange={(e) => setKind(e.target.value)}>
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Text file (optional)">
          <input
            type="file"
            accept=".txt,.md"
            className={INPUT}
            onChange={(e) => void e.target.files?.[0]?.text().then(setContent)}
          />
        </Field>
        <Field label="Text">
          <textarea
            className={`${INPUT} min-h-40`}
            required
            maxLength={200000}
            value={content}
            onChange={(e) => setContent(e.target.value)}
          />
        </Field>
        {error && <Note tone="bad">{error}</Note>}
        <Button main type="submit" disabled={saving}>
          {saving ? "Adding…" : "Add document"}
        </Button>
      </form>
    </Section>
  );
}

export default function KnowledgePage() {
  const { request, canEdit } = useSession();
  const documents = useApi<Document[]>("/knowledge");
  const [error, setError] = useState<string | null>(null);

  const toggle = async (document: Document) => {
    setError(null);
    try {
      await request(`/knowledge/${document.id}`, {
        method: "PATCH",
        body: { is_active: !document.is_active },
      });
      documents.reload();
    } catch (err) {
      setError(messageOf(err));
    }
  };

  return (
    <>
      <PageHeader
        title="Knowledge"
        about="Your policies, procedures and technical documents. A model reads them when it judges, explains failures and suggests tests."
      />
      <ModelNote />
      <Loading of={[documents]} />
      {error && <Note tone="bad">{error}</Note>}
      {documents.data?.length === 0 && <Empty title="No documents yet" />}
      {documents.data && documents.data.length > 0 && (
        <div className="mb-8">
          <Table head={["Document", "Kind", "Added", "Used"]}>
            {documents.data.map((d) => (
              <tr key={d.id}>
                <td>
                  <details>
                    <summary className="font-medium">{d.title}</summary>
                    <p className="mt-1 max-h-64 overflow-auto whitespace-pre-line">{d.content}</p>
                  </details>
                </td>
                <td>{d.kind}</td>
                <td className="whitespace-nowrap">{when(d.created_at)}</td>
                <td>
                  {canEdit ? (
                    <Button onClick={() => void toggle(d)}>{d.is_active ? "Retire" : "Restore"}</Button>
                  ) : d.is_active ? (
                    "Yes"
                  ) : (
                    "No"
                  )}
                </td>
              </tr>
            ))}
          </Table>
        </div>
      )}
      <Search />
      {canEdit && <Add done={documents.reload} />}
    </>
  );
}
