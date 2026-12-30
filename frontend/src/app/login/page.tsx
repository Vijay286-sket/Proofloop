"use client";

import { useRouter } from "next/navigation";
import React, { useEffect, useState } from "react";
import { Button, Field, INPUT, Note } from "@/components/ui";
import { messageOf } from "@/lib/data";
import { useSession } from "@/lib/session";

/** Only paths inside this app, so that a link cannot send people elsewhere after login. */
function nextPage(): string {
  const next = new URLSearchParams(window.location.search).get("next") ?? "/";
  return /^\/(?![/\\])/.test(next) ? next : "/";
}

export default function LoginPage() {
  const { status, expired, signIn, register } = useSession();
  const router = useRouter();
  const [isNew, setIsNew] = useState(false);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (status === "signed-in") router.replace(nextPage());
  }, [status, router]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await (isNew ? register(email, fullName, password) : signIn(email, password));
    } catch (err) {
      setError(messageOf(err));
    }
    setBusy(false);
  };

  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center p-6">
      <h1 className="text-xl font-semibold">ProofLoop</h1>
      <p className="mt-1 mb-6 text-muted">
        Test your AI agent before it causes damage. ProofLoop runs it many times in a pretend
        environment and checks what it really did.
      </p>
      {expired && <Note tone="warn">Your session ended. Sign in again.</Note>}
      {status === "unreachable" && (
        <Note tone="bad">Cannot reach the ProofLoop server. Is it running?</Note>
      )}
      {error && <Note tone="bad">{error}</Note>}
      <form onSubmit={submit} className="space-y-4">
        {isNew && (
          <Field label="Your name">
            <input
              className={INPUT}
              required
              autoComplete="name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
            />
          </Field>
        )}
        <Field label="Email">
          <input
            className={INPUT}
            type="email"
            required
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Password" hint={isNew ? "At least 10 characters." : undefined}>
          <input
            className={INPUT}
            type="password"
            required
            minLength={isNew ? 10 : undefined}
            autoComplete={isNew ? "new-password" : "current-password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        <Button main type="submit" disabled={busy} className="w-full">
          {busy ? "One moment…" : isNew ? "Create account" : "Sign in"}
        </Button>
      </form>
      <p className="mt-4 text-muted">
        {isNew ? "Have an account?" : "No account?"}{" "}
        <button
          type="button"
          className="min-h-9 text-ink underline underline-offset-4"
          onClick={() => {
            setIsNew(!isNew);
            setError(null);
          }}
        >
          {isNew ? "Sign in" : "Create one"}
        </button>
      </p>
    </main>
  );
}
