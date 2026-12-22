"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import { apiRequest, getApiBaseUrl } from "@/lib/api";

export default function SettingsPage() {
  const { user } = useAuth();
  const [liveness, setLiveness] = useState<Record<string, unknown> | null>(null);
  const [readiness, setReadiness] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    apiRequest<Record<string, unknown>>("/health")
      .then(setLiveness)
      .catch(() => setLiveness({ status: "unreachable" }));
    apiRequest<Record<string, unknown>>("/api/v1/health")
      .then(setReadiness)
      .catch(() => setReadiness({ status: "unavailable" }));
  }, []);

  return (
    <div className="space-y-5">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-900">System Health & Session</h1>
        <p className="text-xs text-slate-500">
          Backend liveness, PostgreSQL dependency readiness, and authenticated operator identity.
        </p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        <div className="bg-white border border-slate-200 rounded-md p-4 space-y-3">
          <div className="text-xs font-semibold uppercase tracking-wider text-slate-600">
            Service Endpoints
          </div>
          <div className="font-mono text-[11px] text-slate-500">API Base: {getApiBaseUrl()}</div>
          <div className="flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs">
            <span className="font-mono">GET /health</span>
            <StatusBadge value={String(liveness?.status || "checking")} />
          </div>
          <div className="flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs">
            <span className="font-mono">GET /api/v1/health</span>
            <StatusBadge value={String(readiness?.status || "checking")} />
          </div>
        </div>

        <div className="bg-white border border-slate-200 rounded-md p-4 space-y-2">
          <div className="text-xs font-semibold uppercase tracking-wider text-slate-600">
            Operator Session
          </div>
          {user ? (
            <div className="text-xs font-mono space-y-1.5 text-slate-700 pt-1">
              <div>Email: {user.email}</div>
              <div>Name: {user.full_name}</div>
              <div>Role: {user.role}</div>
            </div>
          ) : (
            <p className="text-xs text-slate-500">Not authenticated.</p>
          )}
        </div>
      </div>
    </div>
  );
}
