"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import React, { useEffect } from "react";
import { Button, Empty } from "@/components/ui";
import { useSession } from "@/lib/session";

const PAGES = [
  ["/", "Overview"],
  ["/agents", "Agents"],
  ["/tests", "Tests"],
  ["/environments", "Environments"],
  ["/knowledge", "Knowledge"],
  ["/runs", "Runs"],
  ["/settings", "Settings"],
] as const;

export function Shell({ children }: { children: React.ReactNode }) {
  const { status, user, projects, project, openProject, signOut, refresh } = useSession();
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (status !== "signed-out") return;
    const here = window.location.pathname + window.location.search;
    router.replace(here === "/" ? "/login" : `/login?next=${encodeURIComponent(here)}`);
  }, [status, router]);

  if (status === "unreachable") {
    return (
      <main className="mx-auto max-w-lg p-6">
        <Empty
          title="Cannot reach the ProofLoop server"
          action={<Button onClick={() => void refresh()}>Try again</Button>}
        >
          Check that the backend is running.
        </Empty>
      </main>
    );
  }
  if (status !== "signed-in" || !user) return <p className="p-6 text-muted">Loading…</p>;

  const current = (href: string) =>
    href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);

  return (
    <div className="min-h-dvh">
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:absolute focus:z-10 focus:bg-page focus:p-3"
      >
        Skip to content
      </a>
      <header className="flex min-h-13 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-4 py-2">
        <Link href="/" className="font-semibold">
          ProofLoop
        </Link>
        <span aria-hidden className="text-line-strong">
          /
        </span>
        {projects.length > 1 ? (
          <select
            aria-label="Project"
            value={project?.id}
            onChange={(e) => {
              openProject(e.target.value);
              router.push("/"); // What was open belongs to the other project.
            }}
            className="min-h-9 max-w-36 sm:max-w-56 rounded-md border border-line bg-page px-2"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        ) : (
          <span className="truncate">{project?.name ?? "No project"}</span>
        )}
        <div className="ml-auto flex items-center gap-3">
          <span className="hidden text-muted sm:inline">
            {user.email}
            {project && ` · ${project.role}`}
          </span>
          <Button onClick={signOut}>Sign out</Button>
        </div>
      </header>
      <div className="md:grid md:grid-cols-[12rem_minmax(0,1fr)]">
        <nav
          aria-label="Main"
          className="flex gap-1 overflow-x-auto border-b border-line p-2 md:sticky md:top-0 md:h-dvh md:flex-col md:border-r md:border-b-0 md:p-3"
        >
          {PAGES.map(([href, text]) => (
            <Link
              key={href}
              href={href}
              aria-current={current(href) ? "page" : undefined}
              className={`flex min-h-9 items-center rounded-md px-3 whitespace-nowrap ${
                current(href) ? "bg-subtle font-medium" : "text-muted hover:bg-subtle hover:text-ink"
              }`}
            >
              {text}
            </Link>
          ))}
        </nav>
        <main id="content" className="min-w-0 max-w-6xl p-4 md:p-8">
          {project ? (
            children
          ) : (
            <Empty title="You are not in a project yet">
              Ask an admin to add {user.email} to a project, then load this page again.
            </Empty>
          )}
        </main>
      </div>
    </div>
  );
}
