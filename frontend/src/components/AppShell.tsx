"use client";

import React, { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  BarChart3,
  Bot,
  CheckCircle2,
  FileText,
  FlaskConical,
  FolderKanban,
  LayoutDashboard,
  LogOut,
  Menu,
  Settings,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import { useAuth } from "@/components/AuthContext";

const NAV_ITEMS = [
  { href: "/", label: "Command Centre", icon: LayoutDashboard },
  { href: "/agents", label: "Agent Registry", icon: Bot },
  { href: "/scenarios", label: "Scenarios", icon: FolderKanban },
  { href: "/trials", label: "Test Results", icon: FlaskConical },
  { href: "/runs", label: "Trace Explorer", icon: Activity },
  { href: "/evaluations", label: "Evaluations", icon: CheckCircle2 },
  { href: "/impacts", label: "Business Impact", icon: BarChart3 },
  { href: "/release-assessments", label: "Release Decisions", icon: ShieldCheck },
  { href: "/reports", label: "Assurance Reports", icon: FileText },
  { href: "/settings", label: "System Health", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { user, logout } = useAuth();
  const [mobileOpen, setMobileOpen] = useState(false);

  return (
    <div className="min-h-screen bg-[#f4f5f7] text-slate-900 flex">
      {/* Graphite Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-60 bg-[#0d1117] text-slate-200 border-r border-zinc-800 flex flex-col transition-transform lg:static lg:translate-x-0 ${
          mobileOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex items-center justify-between h-12 px-4 border-b border-zinc-800">
          <Link href="/" className="flex items-center gap-2">
            <div className="h-5 w-5 rounded bg-blue-600 flex items-center justify-center text-[11px] font-bold text-white">
              PL
            </div>
            <span className="text-sm font-semibold tracking-tight text-white">ProofLoop</span>
            <span className="text-[10px] font-mono text-zinc-500 uppercase">v0.1</span>
          </Link>
          <button
            type="button"
            aria-label="Close navigation"
            className="lg:hidden text-zinc-400 hover:text-white"
            onClick={() => setMobileOpen(false)}
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto px-2.5 py-3 space-y-0.5" aria-label="Main navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active =
              item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                className={`flex items-center gap-2.5 rounded px-2.5 py-1.5 text-[13px] font-medium transition-colors ${
                  active
                    ? "bg-zinc-800 text-white border-l-2 border-blue-500"
                    : "text-zinc-400 hover:bg-zinc-800/60 hover:text-zinc-100"
                }`}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" />
                {item.label}
              </Link>
            );
          })}
        </nav>

        <div className="border-t border-zinc-800 p-3">
          <div className="flex items-start gap-2 rounded border border-zinc-800 bg-zinc-900/70 px-2.5 py-2 text-[11px] text-zinc-400">
            <ShieldAlert className="h-3.5 w-3.5 text-amber-400 shrink-0 mt-0.5" />
            <span>Simulated execution boundary. No live financial actions.</span>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="sticky top-0 z-30 h-12 bg-white border-b border-slate-200 px-4 sm:px-6 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <button
              type="button"
              aria-label="Open navigation"
              className="lg:hidden rounded p-1 text-slate-600 hover:bg-slate-100"
              onClick={() => setMobileOpen(true)}
            >
              <Menu className="h-4 w-4" />
            </button>
            <span className="text-xs font-mono uppercase tracking-wider text-slate-500">
              AI Agent Decision Assurance
            </span>
          </div>

          <div className="flex items-center gap-3">
            {user ? (
              <>
                <div className="hidden sm:flex items-center gap-2 text-xs">
                  <span className="font-mono text-slate-700">{user.email}</span>
                  <span className="rounded border border-slate-300 bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-700">
                    {user.role}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={logout}
                  className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <LogOut className="h-3 w-3" />
                  Sign out
                </button>
              </>
            ) : (
              <Link
                href="/login"
                className="inline-flex items-center rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700"
              >
                Sign in
              </Link>
            )}
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 max-w-[1440px] w-full mx-auto">{children}</main>
      </div>
    </div>
  );
}
