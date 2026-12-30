"use client";

import Link from "next/link";
import React from "react";
import { Label, Tone } from "@/lib/text";

const TEXT: Record<Tone, string> = {
  ok: "text-ok",
  bad: "text-bad",
  warn: "text-warn",
  busy: "text-busy",
  none: "text-muted",
};
const DOT: Record<Tone, string> = {
  ok: "bg-ok",
  bad: "bg-bad",
  warn: "bg-warn",
  busy: "bg-busy",
  none: "bg-line-strong",
};
export const SOFT: Record<Tone, string> = {
  ok: "bg-ok-soft text-ok",
  bad: "bg-bad-soft text-bad",
  warn: "bg-warn-soft text-warn",
  busy: "bg-busy-soft text-busy",
  none: "bg-subtle text-muted",
};

export function Status({ label }: { label: Label }) {
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap ${TEXT[label.tone]}`}>
      <span aria-hidden className={`size-2 rounded-full ${DOT[label.tone]}`} />
      {label.text}
    </span>
  );
}

export function PageHeader({
  title,
  parent,
  about,
  children,
}: {
  title: React.ReactNode;
  parent?: { href: string; text: string };
  about?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <header className="mb-6 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        {parent && (
          <Link href={parent.href} className="text-muted hover:text-ink hover:underline">
            {parent.text}
          </Link>
        )}
        <h1 className="text-xl font-semibold text-balance">{title}</h1>
        {about && <div className="mt-1 max-w-2xl text-muted">{about}</div>}
      </div>
      {children && <div className="flex flex-wrap gap-2">{children}</div>}
    </header>
  );
}

const BUTTON =
  "inline-flex min-h-9 items-center justify-center rounded-md border px-3 font-medium whitespace-nowrap disabled:opacity-50";
const MAIN = "border-ink bg-ink text-page hover:opacity-85";
const PLAIN = "border-line bg-page hover:bg-subtle";

export function Button({
  main,
  className = "",
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { main?: boolean }) {
  return (
    <button type="button" {...props} className={`${BUTTON} ${main ? MAIN : PLAIN} ${className}`} />
  );
}

export function ButtonLink({
  main,
  href,
  children,
}: {
  main?: boolean;
  href: string;
  children: React.ReactNode;
}) {
  return (
    <Link href={href} className={`${BUTTON} ${main ? MAIN : PLAIN}`}>
      {children}
    </Link>
  );
}

export function Section({
  title,
  about,
  action,
  children,
}: {
  title: string;
  about?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="mb-8">
      <div className="mb-2 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="font-semibold">{title}</h2>
          {about && <p className="max-w-2xl text-muted">{about}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

/** A bordered table that scrolls sideways on small screens. */
export function Table({ head, children }: { head: React.ReactNode[]; children: React.ReactNode }) {
  return (
    <div className="overflow-x-auto rounded-md border border-line">
      <table className="w-full text-left [&_td]:px-3 [&_td]:py-2.5 [&_td]:align-top [&_th]:px-3 [&_th]:py-2 [&_tbody_tr]:border-t [&_tbody_tr]:border-line">
        <thead className="bg-subtle text-muted">
          <tr>
            {head.map((cell, i) => (
              <th key={i} scope="col" className="font-medium whitespace-nowrap">
                {cell}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function RowLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <Link href={href} className="font-medium underline-offset-4 hover:underline">
      {children}
    </Link>
  );
}

export function Empty({
  title,
  children,
  action,
}: {
  title: string;
  children?: React.ReactNode;
  action?: React.ReactNode;
}) {
  return (
    <div className="rounded-md border border-dashed border-line-strong p-6">
      <p className="font-medium">{title}</p>
      {children && <div className="mt-1 max-w-xl text-muted">{children}</div>}
      {action && <div className="mt-4 flex gap-2">{action}</div>}
    </div>
  );
}

export function Note({ tone = "none", children }: { tone?: Tone; children: React.ReactNode }) {
  return (
    <div
      role={tone === "bad" ? "alert" : undefined}
      className={`mb-4 rounded-md px-3 py-2 whitespace-pre-line ${
        tone === "none" ? "bg-subtle text-ink" : SOFT[tone]
      }`}
    >
      {children}
    </div>
  );
}

/** Shows an error or a loading message. Shows nothing once the data is there. */
export function Loading({ of }: { of: Array<{ data: unknown; error: string | null }> }) {
  const errors = [...new Set(of.map((item) => item.error).filter(Boolean))];
  if (errors.length > 0) return <Note tone="bad">{errors.join("\n")}</Note>;
  if (of.some((item) => item.data === undefined)) return <p className="text-muted">Loading…</p>;
  return null;
}

export function Facts({ items }: { items: Array<[string, React.ReactNode]> }) {
  return (
    <dl className="mb-8 grid grid-cols-2 gap-px overflow-hidden rounded-md border border-line bg-line sm:grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]">
      {items.map(([name, value]) => (
        <div key={name} className="bg-page px-3 py-2.5 max-sm:last:odd:col-span-2">
          <dt className="text-muted">{name}</dt>
          <dd className="font-medium break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function JsonBlock({ value }: { value: unknown }) {
  return (
    <pre
      tabIndex={0}
      className="max-h-96 overflow-auto rounded-md border border-line bg-subtle p-3 font-mono text-[13px]"
    >
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export const Code = ({ children }: { children: React.ReactNode }) => (
  <code className="font-mono text-[13px] break-all">{children}</code>
);

export const INPUT =
  "min-h-9 w-full rounded-md border border-line-strong bg-page px-2.5 py-1.5 text-ink placeholder:text-muted disabled:opacity-60";

export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <label className="block">
      <span className="mb-1 block font-medium">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-muted">{hint}</span>}
    </label>
  );
}

export function Tabs<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: Array<[T, string]>;
  value: T;
  onChange: (value: T) => void;
  label: string;
}) {
  return (
    <div role="group" aria-label={label} className="mb-3 flex gap-4 overflow-x-auto border-b border-line">
      {options.map(([key, text]) => (
        <button
          key={key}
          type="button"
          aria-pressed={key === value}
          onClick={() => onChange(key)}
          className={`-mb-px min-h-9 border-b-2 whitespace-nowrap ${
            key === value
              ? "border-ink font-medium"
              : "border-transparent text-muted hover:text-ink"
          }`}
        >
          {text}
        </button>
      ))}
    </div>
  );
}
