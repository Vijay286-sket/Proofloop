"use client";

import React, { useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/components/AuthContext";

export default function LoginPage() {
  const { login, register } = useAuth();
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      if (mode === "login") {
        await login(email, password);
      } else {
        await register(email, fullName, password);
      }
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="max-w-sm mx-auto mt-12 bg-white rounded-md border border-slate-200 p-6">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-base font-semibold text-slate-900">
          {mode === "login" ? "Authenticate to ProofLoop" : "Register Viewer Account"}
        </h1>
        <p className="text-xs text-slate-500 mt-1">
          {mode === "login"
            ? "JWT Bearer session for agent assurance & release governance."
            : "Public registration assigns read-only viewer permissions."}
        </p>
      </div>

      {error && (
        <div className="mt-4 rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      <form onSubmit={onSubmit} className="mt-4 space-y-3">
        {mode === "register" && (
          <div>
            <label htmlFor="fullName" className="block text-xs font-medium text-slate-700">
              Full Name
            </label>
            <input
              id="fullName"
              type="text"
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm focus:border-blue-600 focus:outline-none"
            />
          </div>
        )}
        <div>
          <label htmlFor="email" className="block text-xs font-medium text-slate-700">
            Email
          </label>
          <input
            id="email"
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm focus:border-blue-600 focus:outline-none"
          />
        </div>
        <div>
          <label htmlFor="password" className="block text-xs font-medium text-slate-700">
            Password
          </label>
          <input
            id="password"
            type="password"
            required
            minLength={12}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm focus:border-blue-600 focus:outline-none"
          />
        </div>

        <button
          type="submit"
          disabled={submitting}
          className="w-full rounded bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          {submitting ? "Authenticating..." : mode === "login" ? "Sign in" : "Create account"}
        </button>
      </form>

      <div className="mt-4 pt-3 border-t border-slate-200 text-center text-xs text-slate-600">
        {mode === "login" ? (
          <button
            type="button"
            className="text-blue-600 hover:underline"
            onClick={() => setMode("register")}
          >
            Register a viewer account
          </button>
        ) : (
          <button
            type="button"
            className="text-blue-600 hover:underline"
            onClick={() => setMode("login")}
          >
            Back to sign in
          </button>
        )}
      </div>
    </div>
  );
}
