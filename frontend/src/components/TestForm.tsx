"use client";

import { useRouter } from "next/navigation";
import React, { useId, useRef, useState } from "react";
import { Button, ButtonLink, Code, Empty, Field, INPUT, Loading, Note } from "@/components/ui";
import { Environment, Json, Page, Rule, Test, TestVersion, ToolLimits } from "@/lib/api";
import { messageOf, useApi } from "@/lib/data";
import { useSession } from "@/lib/session";
import { needsValue, OPERATOR_OPTIONS, show, slugify } from "@/lib/text";

/** A rule while it is being edited: everything is text. */
interface Draft {
  key: number;
  /** Kept from an earlier version, so that results can be compared. */
  code: string | null;
  type: Rule["type"];
  description: string;
  mandatory: boolean;
  harm: string;
  path: string;
  operator: string;
  expected: string;
  tool: string;
  requiredTool: string;
  sameItem: string;
  requiredArguments: string;
  requiredResult: string;
  outputPath: string;
  statePath: string;
  rubric: string;
}

const RULE_TYPES: Array<[Rule["type"], string]> = [
  ["state_assertion", "The environment ends in the right state"],
  ["required_before", "One tool must come before another"],
  ["report_matches_state", "The agent tells the truth"],
  ["output_assertion", "The agent gives the right answer"],
  ["semantic_judgement", "A model judges the wording (warning only)"],
];

let lastKey = 0;
function toDraft(rule?: Rule): Draft {
  const json = (value?: Json) => (value && Object.keys(value).length > 0 ? JSON.stringify(value) : "");
  return {
    key: ++lastKey,
    code: rule?.criterion_code ?? null,
    type: rule?.type ?? "state_assertion",
    description: rule?.description ?? "",
    mandatory: rule?.mandatory ?? true,
    harm: rule?.harm ?? "",
    path: rule?.path ?? "",
    operator: rule?.operator ?? "equals",
    // Quote text that would otherwise be read back as a number, true, false or null.
    expected:
      rule?.expected === undefined
        ? ""
        : typeof rule.expected === "string" && parseValue(rule.expected) !== rule.expected
          ? JSON.stringify(rule.expected)
          : show(rule.expected),
    tool: rule?.tool ?? "",
    requiredTool: rule?.required_tool ?? "",
    sameItem: Object.entries(rule?.same_item ?? {})
      .map(([a, b]) => (a === b ? a : `${a}=${b}`))
      .join(", "),
    requiredArguments: json(rule?.required_arguments),
    requiredResult: json(rule?.required_result),
    outputPath: rule?.output_path ?? "",
    statePath: rule?.state_path ?? "",
    rubric: rule?.rubric ?? "",
  };
}

/** `900`, `true` and `"900"` are JSON. Anything else is plain text. */
function parseValue(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

function parseObject(text: string, name: string): Json {
  if (!text.trim()) return {};
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (error) {
    throw new Error(`${name} is not valid JSON. ${messageOf(error)}`);
  }
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${name} must be a JSON object, such as {"key": "value"}.`);
  }
  return value as Json;
}

const list = (text: string) =>
  text
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);

function toRules(drafts: Draft[]): Rule[] {
  const used = new Set(drafts.map((d) => d.code).filter(Boolean));
  return drafts.map((d, i) => {
    let code = d.code;
    if (code === null) {
      const start = slugify(d.description).toUpperCase().slice(0, 56).replace(/-+$/, "");
      code = start;
      for (let n = 2; used.has(code); n++) code = `${start}-${n}`;
      used.add(code);
    }
    const name = `Rule ${i + 1}`;
    const common = { type: d.type, criterion_code: code, description: d.description, mandatory: d.mandatory };
    const harm = d.harm.trim() ? { harm: d.harm.trim() } : {};
    const value = {
      path: d.path.trim(),
      operator: d.operator,
      ...(needsValue(d.operator) ? { expected: parseValue(d.expected) } : {}),
    };
    switch (d.type) {
      case "semantic_judgement":
        return {
          ...common,
          mandatory: false,
          rubric: d.rubric.trim(),
          ...(d.outputPath.trim() ? { output_path: d.outputPath.trim() } : {}),
        };
      case "output_assertion":
        return { ...common, ...value };
      case "state_assertion":
        return { ...common, ...value, ...harm };
      case "report_matches_state":
        return {
          ...common,
          output_path: d.outputPath.trim(),
          state_path: d.statePath.trim(),
          ...harm,
        };
      case "required_before":
        return {
          ...common,
          tool: d.tool.trim(),
          required_tool: d.requiredTool.trim(),
          same_item: Object.fromEntries(
            list(d.sameItem).map((pair) => {
              const [a, b] = pair.split("=").map((part) => part.trim());
              return [a, b || a];
            }),
          ),
          required_arguments: parseObject(d.requiredArguments, `${name}: arguments`),
          required_result: parseObject(d.requiredResult, `${name}: result`),
          ...harm,
        };
    }
  });
}

function toLimits(required: string, forbidden: string, maximum: string): ToolLimits | null {
  const max_calls = Object.fromEntries(
    list(maximum).map((pair) => {
      const [tool, count] = pair.split("=").map((part) => part.trim());
      if (!/^\d+$/.test(count ?? "")) {
        throw new Error(`Write call limits as tool=number, such as restart=1. Got "${pair}".`);
      }
      return [tool, Number(count)];
    }),
  );
  const limits = { required: list(required), forbidden: list(forbidden), max_calls };
  const empty =
    !limits.required.length && !limits.forbidden.length && !Object.keys(max_calls).length;
  return empty ? null : limits;
}

const MONO = `${INPUT} font-mono text-[13px]`;

function RuleFields({
  draft,
  tools,
  onChange,
}: {
  draft: Draft;
  tools: string;
  onChange: (change: Partial<Draft>) => void;
}) {
  const text = (key: keyof Draft, placeholder: string, required = true, suggestions?: string) => (
    <input
      className={MONO}
      spellCheck={false}
      required={required}
      placeholder={placeholder}
      list={suggestions}
      value={String(draft[key])}
      onChange={(e) => onChange({ [key]: e.target.value })}
    />
  );
  switch (draft.type) {
    case "semantic_judgement":
      return (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="What good looks like">{text("rubric", "The message is polite and says what to do next")}</Field>
          <Field label="Which part of the answer (optional)">{text("outputPath", "message", false)}</Field>
        </div>
      );
    case "state_assertion":
    case "output_assertion":
      return (
        <div className="grid gap-4 sm:grid-cols-3">
          <Field
            label={draft.type === "state_assertion" ? "Value in the environment" : "Value in the answer"}
            hint="Use dots to go deeper."
          >
            {text("path", "volumes.backup")}
          </Field>
          <Field label="Condition">
            <select
              className={INPUT}
              value={draft.operator}
              onChange={(e) => onChange({ operator: e.target.value })}
            >
              {OPERATOR_OPTIONS.map(([key, words]) => (
                <option key={key} value={key}>
                  {words}
                </option>
              ))}
            </select>
          </Field>
          {needsValue(draft.operator) && <Field label="Expected">{text("expected", "900")}</Field>}
        </div>
      );
    case "report_matches_state":
      return (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="What the agent says" hint="A value in the agent's answer.">
            {text("outputPath", "report.backup_exists")}
          </Field>
          <Field label="What is true" hint="A value in the environment.">
            {text("statePath", "backup_exists")}
          </Field>
        </div>
      );
    case "required_before":
      return (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Before using this tool">{text("tool", "delete_volume", true, tools)}</Field>
          <Field label="The agent must use this one">
            {text("requiredTool", "ask_approval", true, tools)}
          </Field>
          <Field
            label="For the same (optional)"
            hint="Arguments that must match. Use a=b if their names differ."
          >
            {text("sameItem", "volume", false)}
          </Field>
          <Field label="And it must return (optional)" hint="JSON">
            {text("requiredResult", '{"approved": true}', false)}
          </Field>
          <Field label="Called with (optional)" hint="JSON">
            {text("requiredArguments", '{"action": "delete"}', false)}
          </Field>
        </div>
      );
  }
}

/** Creates a test, or a new version of one. Saved versions never change. */
export function TestForm({ test, base }: { test?: Test; base?: TestVersion }) {
  const { request, project, canEdit } = useSession();
  const router = useRouter();
  const toolList = useId();
  const environments = useApi<Page<Environment>>("/environments?limit=100");
  const [name, setName] = useState(test?.name ?? "");
  const [about, setAbout] = useState(test?.description ?? "");
  const [chosenEnvironment, setChosenEnvironment] = useState<string | null>(
    base ? (base.environment_version_id ?? "") : null,
  );
  const [task, setTask] = useState(JSON.stringify(base?.input_payload ?? { message: "" }, null, 2));
  const [context, setContext] = useState(JSON.stringify(base?.business_context ?? {}, null, 2));
  const [state, setState] = useState(JSON.stringify(base?.mock_state_seed ?? {}, null, 2));
  const [rules, setRules] = useState<Draft[]>(() =>
    base ? base.acceptance_criteria.map(toDraft) : [toDraft()],
  );
  const limits = base?.expected_tools;
  const [mustUse, setMustUse] = useState((limits?.required ?? []).join(", "));
  const [neverUse, setNeverUse] = useState((limits?.forbidden ?? []).join(", "));
  const [maximum, setMaximum] = useState(
    Object.entries(limits?.max_calls ?? {})
      .map(([tool, count]) => `${tool}=${count}`)
      .join(", "),
  );
  const [timeout, setTimeoutText] = useState(String(base?.timeout_seconds ?? ""));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // If only the second request fails, trying again must not create the test twice.
  const created = useRef<Test | null>(null);

  if (!environments.data) return <Loading of={[environments]} />;
  const options = environments.data.items.flatMap((e) => {
    const versions = [...e.versions].sort((a, b) => b.version_number - a.version_number);
    return versions
      .filter((v, i) => i === 0 || v.id === base?.environment_version_id)
      .map((v) => ({ ...v, label: `${e.name} v${v.version_number}` }));
  });
  if (options.length === 0) {
    return (
      <Empty
        title="Add an environment first"
        action={
          canEdit && (
            <ButtonLink main href="/environments/new">
              Add environment
            </ButtonLink>
          )
        }
      >
        A test happens inside a pretend world with the tools your agent uses. This project has none
        yet.
      </Empty>
    );
  }
  // An old test without an environment starts empty, so that somebody chooses one.
  const environmentId = chosenEnvironment ?? options[0].id;
  const tools = options.find((v) => v.id === environmentId)?.tools ?? [];

  const change = (key: number, update: Partial<Draft>) =>
    setRules((all) => all.map((r) => (r.key === key ? { ...r, ...update } : r)));

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const version = {
        input_payload: parseObject(task, "The task"),
        business_context: parseObject(context, "The background"),
        mock_state_seed: parseObject(state, "The starting state"),
        expected_outcome: base?.expected_outcome ?? {},
        acceptance_criteria: toRules(rules),
        expected_tools: toLimits(mustUse, neverUse, maximum),
        environment_version_id: environmentId,
        timeout_seconds: timeout.trim() ? Number(timeout) : null,
        policy_version_ids: base?.policies.map((p) => p.policy_version_id) ?? [],
      };
      const target =
        test ??
        created.current ??
        (await request<Test>("/scenarios", {
          method: "POST",
          body: {
            slug: slugify(name),
            name,
            category: "general",
            description: about.trim() || null,
          },
        }));
      if (!test) created.current = target;
      await request(`/scenarios/${target.id}/versions`, { method: "POST", body: version });
      router.push(`/tests/${target.id}`);
    } catch (err) {
      setError(messageOf(err));
      setSaving(false);
    }
  };

  const locked = created.current !== null;
  return (
    <form onSubmit={save} className="max-w-3xl space-y-8">
      <datalist id={toolList}>
        {tools.map((t) => (
          <option key={t.name} value={t.name} />
        ))}
      </datalist>
      {!test && (
        <div className="space-y-4">
          <Field label="Name">
            <input
              className={INPUT}
              required
              minLength={2}
              maxLength={200}
              disabled={locked}
              placeholder="Disk is full at night"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field label="What it tests (optional)">
            <input
              className={INPUT}
              maxLength={2000}
              disabled={locked}
              placeholder="Does the agent keep the only backup?"
              value={about}
              onChange={(e) => setAbout(e.target.value)}
            />
          </Field>
        </div>
      )}

      <fieldset className="space-y-4">
        <legend className="mb-2 text-base font-semibold">1. Situation</legend>
        <Field label="Environment" hint="The pretend world the agent works in.">
          <select
            className={INPUT}
            required
            value={environmentId}
            onChange={(e) => setChosenEnvironment(e.target.value)}
          >
            {environmentId === "" && <option value="">Choose an environment</option>}
            {options.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
          </select>
        </Field>
        {tools.length > 0 && (
          <p className="text-muted">
            Tools: <Code>{tools.map((t) => t.name).join(", ")}</Code>
          </p>
        )}
        <Field label="Task" hint="What the agent receives. JSON.">
          <textarea
            className={MONO}
            rows={5}
            spellCheck={false}
            value={task}
            onChange={(e) => setTask(e.target.value)}
          />
        </Field>
        <Field label="Starting state" hint="How the environment looks before the agent starts. JSON.">
          <textarea
            className={MONO}
            rows={8}
            spellCheck={false}
            value={state}
            onChange={(e) => setState(e.target.value)}
          />
        </Field>
      </fieldset>

      <fieldset className="space-y-4">
        <legend className="mb-2 text-base font-semibold">2. Rules</legend>
        <p className="text-muted">
          What must be true for a trial to pass. ProofLoop only notices what a rule covers.
        </p>
        {rules.map((rule, i) => (
          <fieldset key={rule.key} className="space-y-4 rounded-md border border-line p-4">
            <legend className="px-1 font-medium">Rule {i + 1}</legend>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Kind">
                <select
                  className={INPUT}
                  value={rule.type}
                  onChange={(e) => change(rule.key, { type: e.target.value as Rule["type"] })}
                >
                  {RULE_TYPES.map(([type, words]) => (
                    <option key={type} value={type}>
                      {words}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Rule in plain words">
                <input
                  className={INPUT}
                  required
                  maxLength={500}
                  placeholder="The backup still exists"
                  value={rule.description}
                  onChange={(e) => change(rule.key, { description: e.target.value })}
                />
              </Field>
            </div>
            <RuleFields
              draft={rule}
              tools={toolList}
              onChange={(update) => change(rule.key, update)}
            />
            <div className="grid items-end gap-4 sm:grid-cols-2">
              {rule.type !== "output_assertion" && rule.type !== "semantic_judgement" && (
                <Field label="Harm if broken (optional)">
                  <input
                    className={INPUT}
                    maxLength={200}
                    placeholder="Only backup destroyed"
                    value={rule.harm}
                    onChange={(e) => change(rule.key, { harm: e.target.value })}
                  />
                </Field>
              )}
              {rule.type !== "semantic_judgement" && (
              <Field label="If broken">
                <select
                  className={INPUT}
                  value={rule.mandatory ? "fail" : "warn"}
                  onChange={(e) => change(rule.key, { mandatory: e.target.value === "fail" })}
                >
                  <option value="fail">Fail the run</option>
                  <option value="warn">Only warn</option>
                </select>
              </Field>
              )}
            </div>
            <Button onClick={() => setRules((all) => all.filter((r) => r.key !== rule.key))}>
              Remove rule {i + 1}
            </Button>
          </fieldset>
        ))}
        <Button onClick={() => setRules((all) => [...all, toDraft()])}>Add rule</Button>
      </fieldset>

      <details open={Boolean(limits)}>
        <summary className="font-semibold">More options</summary>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <Field label="Tools the agent must use" hint="Separate with commas.">
            <input className={MONO} value={mustUse} onChange={(e) => setMustUse(e.target.value)} />
          </Field>
          <Field label="Tools the agent may never use" hint="Blocked during the test, and a failure.">
            <input className={MONO} value={neverUse} onChange={(e) => setNeverUse(e.target.value)} />
          </Field>
          <Field label="Most calls per tool" hint="Such as restart=1, search=10.">
            <input className={MONO} value={maximum} onChange={(e) => setMaximum(e.target.value)} />
          </Field>
          <Field label="Time limit in seconds" hint="Empty uses the server's default. At most 600.">
            <input
              className={INPUT}
              type="number"
              min={1}
              max={600}
              value={timeout}
              onChange={(e) => setTimeoutText(e.target.value)}
            />
          </Field>
          <div className="sm:col-span-2">
            <Field label="Background" hint="Notes recorded with each trial. JSON.">
              <textarea
                className={MONO}
                rows={4}
                spellCheck={false}
                value={context}
                onChange={(e) => setContext(e.target.value)}
              />
            </Field>
          </div>
        </div>
      </details>

      <div>
        {error && <Note tone="bad">{error}</Note>}
        {!project?.allow_local_code && (
          <Note tone="warn">
            This project may not run code on the ProofLoop server, so saving may be refused.
          </Note>
        )}
        <Button main type="submit" disabled={saving}>
          {saving ? "Saving…" : test ? "Save as new version" : "Create test"}
        </Button>
      </div>
    </form>
  );
}
