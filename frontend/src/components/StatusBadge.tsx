"use client";

import React from "react";

const STYLES: Record<string, string> = {
  ready: "bg-emerald-50 text-emerald-800 border-emerald-300",
  passed: "bg-emerald-50 text-emerald-800 border-emerald-300",
  pass: "bg-emerald-50 text-emerald-800 border-emerald-300",
  completed: "bg-emerald-50 text-emerald-800 border-emerald-300",
  calculated: "bg-emerald-50 text-emerald-800 border-emerald-300",
  current: "bg-emerald-50 text-emerald-800 border-emerald-300",
  verified: "bg-emerald-50 text-emerald-800 border-emerald-300",
  ready_with_conditions: "bg-amber-50 text-amber-800 border-amber-300",
  partial: "bg-amber-50 text-amber-800 border-amber-300",
  stale: "bg-amber-50 text-amber-900 border-amber-300",
  insufficient_evidence: "bg-amber-50 text-amber-800 border-amber-300",
  unknown: "bg-amber-50 text-amber-800 border-amber-300",
  not_applicable: "bg-slate-100 text-slate-600 border-slate-300",
  not_recommended: "bg-red-50 text-red-800 border-red-300",
  failed: "bg-red-50 text-red-800 border-red-300",
  fail: "bg-red-50 text-red-800 border-red-300",
  error: "bg-red-50 text-red-800 border-red-300",
  calculation_error: "bg-red-50 text-red-800 border-red-300",
  timed_out: "bg-red-50 text-red-800 border-red-300",
  high: "bg-red-50 text-red-800 border-red-300",
  critical: "bg-red-100 text-red-900 border-red-400",
  medium: "bg-amber-50 text-amber-800 border-amber-300",
  low: "bg-slate-100 text-slate-700 border-slate-300",
};

export function StatusBadge({ value }: { value: string | null | undefined }) {
  const key = (value || "unknown").toLowerCase();
  const cls = STYLES[key] || "bg-slate-100 text-slate-700 border-slate-300";
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[11px] font-medium uppercase tracking-wide ${cls}`}
    >
      {value || "unknown"}
    </span>
  );
}
