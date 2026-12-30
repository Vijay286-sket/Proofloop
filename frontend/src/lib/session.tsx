"use client";

import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { ApiError, callApi, Project, RequestOptions, User } from "@/lib/api";

export type Request = <T>(path: string, options?: RequestOptions) => Promise<T>;

interface Session {
  /** Unset while the saved login is being checked. */
  status: "checking" | "signed-out" | "signed-in" | "unreachable";
  user: User | null;
  projects: Project[];
  project: Project | null;
  /** May the user change things in this project? The server checks this again. */
  canEdit: boolean;
  expired: boolean;
  request: Request;
  signIn: (email: string, password: string) => Promise<void>;
  register: (email: string, fullName: string, password: string) => Promise<void>;
  signOut: () => void;
  openProject: (id: string) => void;
  /** Read the user and projects again. */
  refresh: () => Promise<void>;
}

const Context = createContext<Session | null>(null);
const TOKEN = "proofloop_access_token";
const PROJECT = "proofloop_project";

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<Session["status"]>("checking");
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [expired, setExpired] = useState(false);

  const end = useCallback((hasExpired: boolean) => {
    sessionStorage.removeItem(TOKEN);
    setToken(null);
    setUser(null);
    setProjects([]);
    setExpired(hasExpired);
    setStatus("signed-out");
  }, []);

  const open = useCallback(
    async (newToken: string) => {
      try {
        const [me, mine] = await Promise.all([
          callApi<User>("/auth/me", {}, { token: newToken }),
          callApi<Project[]>("/projects", {}, { token: newToken }),
        ]);
        sessionStorage.setItem(TOKEN, newToken);
        setToken(newToken);
        setUser(me);
        setProjects(mine);
        setProjectId((now) => now ?? localStorage.getItem(PROJECT));
        setExpired(false);
        setStatus("signed-in");
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) end(true);
        else setStatus("unreachable");
      }
    },
    [end],
  );

  useEffect(() => {
    const saved = sessionStorage.getItem(TOKEN);
    if (saved) void open(saved);
    else setStatus("signed-out");
  }, [open]);

  const project = projects.find((p) => p.id === projectId) ?? projects[0] ?? null;
  const activeId = project?.id ?? null;

  const request = useCallback(
    async <T,>(path: string, options?: RequestOptions): Promise<T> => {
      try {
        return await callApi<T>(path, options, { token, projectId: activeId });
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) end(true);
        throw error;
      }
    },
    [token, activeId, end],
  );

  const signIn = useCallback(
    async (email: string, password: string) => {
      const login = await callApi<{ access_token: string }>("/auth/login", {
        method: "POST",
        body: { email, password },
      });
      await open(login.access_token);
    },
    [open],
  );

  const register = useCallback(
    async (email: string, fullName: string, password: string) => {
      await callApi("/auth/register", {
        method: "POST",
        body: { email, full_name: fullName, password },
      });
      await signIn(email, password);
    },
    [signIn],
  );

  const value = useMemo<Session>(
    () => ({
      status,
      user,
      projects,
      project,
      canEdit: project?.role === "admin" || project?.role === "engineer",
      expired,
      request,
      signIn,
      register,
      signOut: () => end(false),
      openProject: (id) => {
        localStorage.setItem(PROJECT, id);
        setProjectId(id);
      },
      refresh: async () => {
        const saved = token ?? sessionStorage.getItem(TOKEN);
        if (saved) await open(saved);
      },
    }),
    [status, user, projects, project, expired, request, signIn, register, end, open, token],
  );
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useSession(): Session {
  const session = useContext(Context);
  if (!session) throw new Error("useSession must be used inside SessionProvider");
  return session;
}
