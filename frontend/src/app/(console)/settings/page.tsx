"use client";

import React, { useState } from "react";
import {
  Button,
  Code,
  Field,
  INPUT,
  Loading,
  Note,
  PageHeader,
  Section,
  Status,
  Table,
} from "@/components/ui";
import { ApiKey, Member, Project, Role, RunPage } from "@/lib/api";
import { messageOf, useApi } from "@/lib/data";
import { useSession } from "@/lib/session";
import { slugify, when } from "@/lib/text";

const ROLES: Array<[Role, string]> = [
  ["viewer", "Viewer: looks"],
  ["stakeholder", "Stakeholder: looks"],
  ["engineer", "Engineer: runs tests"],
  ["admin", "Admin: manages people"],
];

/** Runs a change, and keeps its error next to the form that caused it. */
function useChange() {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (change: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await change();
    } catch (err) {
      setError(messageOf(err));
    }
    setBusy(false);
  };
  return { error, busy, run };
}

function Members() {
  const { request, user } = useSession();
  const members = useApi<Member[]>("/project/members");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("engineer");
  const { error, busy, run } = useChange();
  return (
    <Section title="Members" about="People need a ProofLoop account before you can add them.">
      {error && <Note tone="bad">{error}</Note>}
      <Loading of={[members]} />
      {members.data?.length === 0 && <p className="text-muted">Nobody has been added yet.</p>}
      {members.data && members.data.length > 0 && (
        <Table head={["Person", "Role", ""]}>
          {members.data.map((m) => (
            <tr key={m.user_id}>
              <td>
                {m.full_name}
                <span className="block text-muted">{m.email}</span>
              </td>
              <td>{m.role}</td>
              <td className="text-right">
                {m.user_id !== user?.id && (
                  <Button
                    disabled={busy}
                    aria-label={`Remove ${m.full_name}`}
                    onClick={() => {
                      if (!window.confirm(`Remove ${m.email} from this project?`)) return;
                      void run(async () => {
                        await request(`/project/members/${m.user_id}`, { method: "DELETE" });
                        members.reload();
                      });
                    }}
                  >
                    Remove
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      <form
        className="mt-4 grid max-w-2xl items-end gap-3 sm:grid-cols-[1fr_1fr_auto]"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await request("/project/members", { method: "POST", body: { email, role } });
            setEmail("");
            members.reload();
          });
        }}
      >
        <Field label="Email">
          <input
            className={INPUT}
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Role">
          <select
            className={INPUT}
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
          >
            {ROLES.map(([key, words]) => (
              <option key={key} value={key}>
                {words}
              </option>
            ))}
          </select>
        </Field>
        <Button type="submit" disabled={busy}>
          Add or change role
        </Button>
      </form>
    </Section>
  );
}

function Keys() {
  const { request } = useSession();
  const keys = useApi<ApiKey[]>("/project/api-keys");
  const [name, setName] = useState("");
  const [secret, setSecret] = useState<string | null>(null);
  const { error, busy, run } = useChange();
  return (
    <Section
      title="API keys"
      about="For your own systems. No part of ProofLoop accepts these keys yet; they are here for the coming command line tool."
    >
      {error && <Note tone="bad">{error}</Note>}
      {secret && (
        <Note>
          Copy this key now. It is not shown again.{"\n"}
          <Code>{secret}</Code>
        </Note>
      )}
      <Loading of={[keys]} />
      {keys.data && keys.data.length > 0 && (
        <Table head={["Name", "Starts with", "Created", ""]}>
          {keys.data.map((k) => (
            <tr key={k.id}>
              <td>{k.name}</td>
              <td>
                <Code>{k.prefix}</Code>
              </td>
              <td className="whitespace-nowrap">{when(k.created_at)}</td>
              <td className="text-right">
                {k.revoked_at ? (
                  <span className="text-muted">Revoked</span>
                ) : (
                  <Button
                    disabled={busy}
                    aria-label={`Revoke ${k.name}`}
                    onClick={() => {
                      if (!window.confirm(`Revoke ${k.name}? This cannot be undone.`)) return;
                      void run(async () => {
                        await request(`/project/api-keys/${k.id}`, { method: "DELETE" });
                        keys.reload();
                      });
                    }}
                  >
                    Revoke
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      <form
        className="mt-4 flex max-w-md items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const made = await request<ApiKey & { key: string }>("/project/api-keys", {
              method: "POST",
              body: { name },
            });
            setSecret(made.key);
            setName("");
            keys.reload();
          });
        }}
      >
        <div className="flex-1">
          <Field label="New key">
            <input
              className={INPUT}
              required
              maxLength={100}
              placeholder="CI server"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" disabled={busy}>
          Create key
        </Button>
      </form>
    </Section>
  );
}

function NewProject() {
  const { request, refresh, openProject } = useSession();
  const [name, setName] = useState("");
  const [local, setLocal] = useState(false);
  const { error, busy, run } = useChange();
  return (
    <Section title="New project" about="Each project keeps its agents, tests and people apart.">
      {error && <Note tone="bad">{error}</Note>}
      <form
        className="max-w-md space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const made = await request<Project>("/projects", {
              method: "POST",
              body: { slug: slugify(name), name, allow_local_code: local },
            });
            await refresh();
            openProject(made.id);
            setName("");
          });
        }}
      >
        <Field label="Name">
          <input
            className={INPUT}
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            className="mt-1"
            checked={local}
            onChange={(e) => setLocal(e.target.checked)}
          />
          <span>
            Allow agent code to run on this server
            <span className="block text-muted">
              Only for people you trust completely. The code is not isolated.
            </span>
          </span>
        </label>
        <Button type="submit" disabled={busy}>
          Create project
        </Button>
      </form>
    </Section>
  );
}

function System() {
  const health = useApi<{
    status: string;
    checks: { database: { status: string; detail?: string | null } };
  }>("/health");
  const runs = useApi<RunPage>("/trial-batches?limit=1");
  return (
    <Section title="System">
      <Loading of={[health, runs]} />
      {health.data && runs.data && (
        <Table head={["Part", "State"]}>
          <tr>
            <td>Server and database</td>
            <td>
              <Status
                label={
                  health.data.status === "ready"
                    ? { text: "Working", tone: "ok" }
                    : { text: health.data.checks.database.detail ?? "Not ready", tone: "bad" }
                }
              />
            </td>
          </tr>
          <tr>
            <td>Worker, which does the runs</td>
            <td>
              <Status
                label={
                  runs.data.worker_online
                    ? { text: "Working", tone: "ok" }
                    : { text: "Not running", tone: "bad" }
                }
              />
            </td>
          </tr>
        </Table>
      )}
    </Section>
  );
}

export default function SettingsPage() {
  const { project, user } = useSession();
  return (
    <>
      <PageHeader title="Settings" about={project?.name} />
      {project?.role === "admin" ? (
        <>
          <Members />
          <Keys key={project.id} />
        </>
      ) : (
        <p className="mb-8 text-muted">
          Your role here is {project?.role}. Only an admin can manage people and keys.
        </p>
      )}
      {user?.role === "admin" && <NewProject />}
      <System />
    </>
  );
}
