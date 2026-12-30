"use client";

import { Field, INPUT } from "@/components/ui";

/** Asks where code lives, instead of asking for a Python import path. */
export function CodeLocation({
  file,
  name,
  nameLabel,
  examples,
  onChange,
}: {
  file: string;
  name: string;
  nameLabel: string;
  examples: [string, string];
  onChange: (file: string, name: string) => void;
}) {
  return (
    <div className="grid gap-4 sm:grid-cols-[2fr_1fr]">
      <Field label="Python file" hint={
          <>
            Path from the code folder on the ProofLoop server. Its top folder must be allowed there,
            in ALLOWED_AGENT_ENTRYPOINT_PREFIXES.
          </>
        }>
        <input
          className={`${INPUT} font-mono text-[13px]`}
          required
          spellCheck={false}
          placeholder={examples[0]}
          value={file}
          onChange={(e) => onChange(e.target.value, name)}
        />
      </Field>
      <Field label={nameLabel}>
        <input
          className={`${INPUT} font-mono text-[13px]`}
          required
          spellCheck={false}
          placeholder={examples[1]}
          value={name}
          onChange={(e) => onChange(file, e.target.value)}
        />
      </Field>
    </div>
  );
}
