"use client";

import { useRouter } from "next/navigation";
import React, { useRef, useState } from "react";
import { CodeLocation } from "@/components/CodeLocation";
import { CONNECTIONS } from "@/components/Connection";
import { Button, Field, INPUT, Note } from "@/components/ui";
import { Agent, AgentVersion } from "@/lib/api";
import { messageOf } from "@/lib/data";
import { useSession } from "@/lib/session";
import { fromEntrypoint, slugify, toEntrypoint } from "@/lib/text";

/** Connects a new agent with its first version, or adds a version to one. */
export function AgentForm({ agent, base }: { agent?: Agent; base?: AgentVersion }) {
  const { request, project } = useSession();
  const router = useRouter();
  const before = base?.entrypoint.includes(":") && !base.entrypoint.includes("//")
    ? fromEntrypoint(base.entrypoint) : { file: "", name: "" };
  const [name, setName] = useState("");
  const [about, setAbout] = useState("");
  const [label, setLabel] = useState(agent ? "" : "v1");
  const [adapter, setAdapter] = useState(
    base?.adapter_type ?? (project?.allow_local_code ? "custom_python" : "sdk"),
  );
  const [code, setCode] = useState(before);
  const [address, setAddress] = useState(base?.adapter_type === "http" ? base.entrypoint : "");
  const [provider, setProvider] = useState(base?.model_provider ?? "");
  const [model, setModel] = useState(base?.model_name ?? "");
  const [revision, setRevision] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // If only the second request fails, trying again must not create the agent twice.
  const created = useRef<Agent | null>(null);

  const local = adapter === "custom_python" || adapter === "langgraph";
  const blocked = local && !project?.allow_local_code;

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const target =
        agent ??
        created.current ??
        (await request<Agent>("/agents", {
          method: "POST",
          body: { slug: slugify(name), name, domain: "general", description: about.trim() || null },
        }));
      if (!agent) created.current = target;
      await request(`/agents/${target.id}/versions`, {
        method: "POST",
        body: {
          version_label: label.trim(),
          adapter_type: adapter,
          entrypoint: local
            ? toEntrypoint(code.file, code.name)
            : adapter === "http"
              ? address.trim()
              : "",
          model_provider: provider.trim() || null,
          model_name: model.trim() || null,
          source_revision: revision.trim() || null,
          config_snapshot: base?.config_snapshot ?? {},
        },
      });
      router.push(`/agents/${target.id}`);
    } catch (err) {
      setError(messageOf(err));
      setSaving(false);
    }
  };

  const locked = created.current !== null;
  return (
    <form onSubmit={save} className="max-w-2xl space-y-4">
      {!agent && (
        <>
          <Field label="Name">
            <input
              className={INPUT}
              required
              minLength={2}
              disabled={locked}
              placeholder="On-call agent"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field label="What it does (optional)">
            <input
              className={INPUT}
              disabled={locked}
              placeholder="Fixes servers when an alarm goes off"
              value={about}
              onChange={(e) => setAbout(e.target.value)}
            />
          </Field>
        </>
      )}
      <Field label="Version name" hint="Any name that tells you what changed.">
        <input
          className={INPUT}
          required
          placeholder="v2"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
        />
      </Field>
      <Field label="How ProofLoop reaches it">
        <select className={INPUT} value={adapter} onChange={(e) => setAdapter(e.target.value)}>
          {Object.entries(CONNECTIONS).map(([key, words]) => (
            <option key={key} value={key}>
              {words}
            </option>
          ))}
        </select>
      </Field>
      {blocked && (
        <Note tone="warn">
          This project may not run code on the ProofLoop server. Choose another way, or ask the
          person who runs your server.
        </Note>
      )}
      {local && !blocked && (
        <CodeLocation
          file={code.file}
          name={code.name}
          nameLabel={adapter === "langgraph" ? "Graph factory" : "Function"}
          examples={["my_agents/on_call.py", adapter === "langgraph" ? "build_graph" : "run"]}
          onChange={(file, fn) => setCode({ file, name: fn })}
        />
      )}
      {adapter === "http" && (
        <Field label="Web address" hint="ProofLoop sends each step of a trial here.">
          <input
            className={INPUT}
            type="url"
            required
            placeholder="https://agents.example.com/proofloop"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
          />
        </Field>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Model provider (optional)">
          <input className={INPUT} value={provider} onChange={(e) => setProvider(e.target.value)} />
        </Field>
        <Field label="Model (optional)">
          <input className={INPUT} value={model} onChange={(e) => setModel(e.target.value)} />
        </Field>
      </div>
      <Field label="Git commit (optional)" hint="So you can find the exact code again.">
        <input className={INPUT} value={revision} onChange={(e) => setRevision(e.target.value)} />
      </Field>
      {error && <Note tone="bad">{error}</Note>}
      <Button main type="submit" disabled={saving || blocked}>
        {saving ? "Saving…" : agent ? "Add version" : "Connect agent"}
      </Button>
    </form>
  );
}
