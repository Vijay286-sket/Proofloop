/** A short piece of example code next to a form. */
export function Sample({ title, code }: { title: string; code: string }) {
  return (
    <details className="mt-8 max-w-2xl" open>
      <summary className="font-medium">{title}</summary>
      <pre
        tabIndex={0}
        className="mt-2 overflow-x-auto rounded-md border border-line bg-subtle p-3 font-mono text-[13px]"
      >
        {code}
      </pre>
    </details>
  );
}
