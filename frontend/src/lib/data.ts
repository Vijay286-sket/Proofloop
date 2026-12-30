"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Agent, AgentVersion, Page, Run, RunPage, Test, TestVersion } from "@/lib/api";
import { Request, useSession } from "@/lib/session";

export function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

export interface Loaded<T> {
  data: T | undefined;
  error: string | null;
  reload: () => void;
}

/**
 * Load data for a key, and again whenever the key or project changes. A null key loads nothing.
 * `every` returns how long to wait before loading again, or null to stop.
 */
export function useLoad<T>(
  key: string | null,
  load: (request: Request) => Promise<T>,
  every?: (data: T) => number | null,
): Loaded<T> {
  const { request, project } = useSession();
  const fullKey = key === null || !project ? null : `${project.id} ${key}`;
  const [state, setState] = useState<{ key: string | null; data?: T; error: string | null }>({
    key: null,
    error: null,
  });
  const [round, setRound] = useState(0);
  const latest = useRef({ load, every });
  useEffect(() => {
    latest.current = { load, every };
  });

  useEffect(() => {
    if (fullKey === null) return;
    let wanted = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const go = async () => {
      try {
        const data = await latest.current.load(request);
        if (!wanted) return;
        setState({ key: fullKey, data, error: null });
        const wait = latest.current.every?.(data) ?? null;
        if (wait !== null) timer = setTimeout(go, wait);
      } catch (error) {
        if (!wanted) return;
        // Keep showing what was loaded before.
        setState((old) => ({
          key: fullKey,
          data: old.key === fullKey ? old.data : undefined,
          error: messageOf(error),
        }));
        if (latest.current.every) timer = setTimeout(go, 10_000);
      }
    };
    void go();
    return () => {
      wanted = false;
      clearTimeout(timer);
    };
  }, [fullKey, request, round]);

  const reload = useCallback(() => setRound((n) => n + 1), []);
  const current = state.key === fullKey;
  return { data: current ? state.data : undefined, error: current ? state.error : null, reload };
}

export function useApi<T>(path: string | null, every?: (data: T) => number | null): Loaded<T> {
  return useLoad<T>(path, (request) => request<T>(path as string), every);
}

/** Read every page of a list. */
export async function loadAll<T>(request: Request, path: string, size = 100): Promise<T[]> {
  const items: T[] = [];
  for (;;) {
    const join = path.includes("?") ? "&" : "?";
    const page = await request<Page<T>>(`${path}${join}limit=${size}&offset=${items.length}`);
    items.push(...page.items);
    if (page.items.length === 0 || items.length >= page.total) return items;
  }
}

export type AgentWithVersions = Agent & { versions: AgentVersion[] };
export type TestWithVersions = Test & { versions: TestVersion[] };

const newest = (a: { created_at: string }, b: { created_at: string }) =>
  b.created_at.localeCompare(a.created_at);

/** All agents, each with its versions, newest first. */
export function useAgents(): Loaded<AgentWithVersions[]> {
  return useLoad("agents and versions", async (request) => {
    const agents = await request<Agent[]>("/agents");
    const versions = await Promise.all(
      agents.map((a) => request<AgentVersion[]>(`/agents/${a.id}/versions`)),
    );
    return agents.map((a, i) => ({ ...a, versions: [...versions[i]].sort(newest) })).sort(newest);
  });
}

/** All tests, each with its versions, newest first. */
export function useTests(): Loaded<TestWithVersions[]> {
  return useLoad("tests and versions", async (request) => {
    const tests = await loadAll<Test>(request, "/scenarios");
    const versions = await Promise.all(
      tests.map((t) => loadAll<TestVersion>(request, `/scenarios/${t.id}/versions`)),
    );
    return tests.map((t, i) => ({
      ...t,
      versions: [...versions[i]].sort((a, b) => b.version_number - a.version_number),
    }));
  });
}

export const isActive = (run: Run) => run.status === "queued" || run.status === "running";

/** The latest 100 runs, refreshed while any of them is going. */
export function useRecentRuns(): Loaded<RunPage> {
  return useApi<RunPage>("/trial-batches?limit=100", (page) =>
    page.items.some(isActive) ? 3000 : null,
  );
}
