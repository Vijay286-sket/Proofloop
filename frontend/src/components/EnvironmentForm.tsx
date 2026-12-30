"use client";

import { useRouter } from "next/navigation";
import React, { useRef, useState } from "react";
import { CodeLocation } from "@/components/CodeLocation";
import { Button, Field, INPUT, Note } from "@/components/ui";
import { Environment } from "@/lib/api";
import { messageOf } from "@/lib/data";
import { useSession } from "@/lib/session";
import { fromEntrypoint, slugify, toEntrypoint } from "@/lib/text";

/** Adds an environment with its first version, or a version to one. */
export function EnvironmentForm({
  environment,
  entrypoint,
  onSaved,
}: {
  environment?: Environment;
  entrypoint?: string;
  onSaved?: () => void;
}) {
  const { request, project } = useSession();
  const router = useRouter();
  const [name, setName] = useState("");
  const [about, setAbout] = useState("");
  const [code, setCode] = useState(entrypoint ? fromEntrypoint(entrypoint) : { file: "", name: "" });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // If only the second request fails, trying again must not create the environment twice.
  const created = useRef<Environment | null>(null);

  if (!project?.allow_local_code) {
    return (
      <Note tone="warn">
        This project may not run code on the ProofLoop server, so environments cannot be added to
        it.
      </Note>
    );
  }

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const target =
        environment ??
        created.current ??
        (await request<Environment>("/environments", {
          method: "POST",
          body: { slug: slugify(name), name, description: about.trim() || null },
        }));
      if (!environment) created.current = target;
      await request(`/environments/${target.id}/versions`, {
        method: "POST",
        body: { entrypoint: toEntrypoint(code.file, code.name) },
      });
      if (onSaved) onSaved();
      else router.push(`/environments/${target.id}`);
    } catch (err) {
      setError(messageOf(err));
    }
    setSaving(false);
  };

  const locked = created.current !== null;
  return (
    <form onSubmit={save} className="max-w-2xl space-y-4">
      {!environment && (
        <>
          <Field label="Name">
            <input
              className={INPUT}
              required
              minLength={2}
              maxLength={200}
              disabled={locked}
              placeholder="Test servers"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field label="What it imitates (optional)">
            <input
              className={INPUT}
              disabled={locked}
              value={about}
              onChange={(e) => setAbout(e.target.value)}
            />
          </Field>
        </>
      )}
      <CodeLocation
        file={code.file}
        name={code.name}
        nameLabel="Class"
        examples={["my_agents/servers.py", "Servers"]}
        onChange={(file, className) => setCode({ file, name: className })}
      />
      {error && <Note tone="bad">{error}</Note>}
      <Button main type="submit" disabled={saving}>
        {saving ? "Reading the code…" : environment ? "Save version" : "Add environment"}
      </Button>
    </form>
  );
}
