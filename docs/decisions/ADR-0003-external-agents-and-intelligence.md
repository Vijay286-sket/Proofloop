# ADR-0003: Testing external agents, and the intelligence layer

- Status: Accepted. The product owner asked for both to be built without further questions
  (2026-12-30), so the choices below are the engineer's and can be revisited.
- Date: 2026-12-30
- Scope: the product owner's "Universal AI Agent Integration" and "AI Intelligence Layer".
  They called these Phase 11 and 12; AGENTS.md already uses those numbers for other work.

## Context

Evaluation, impact, trials and release assessment all read the same thing: a test run, its
ordered events and its final state. New connection methods therefore only need to produce
those, and nothing downstream changes.

## Decision

### Four ways to connect an agent

| Adapter type | Who calls whom | Practice world | Evidence |
|---|---|---|---|
| `custom_python`, `langgraph` | in-process, as before | yes | full |
| `http` | ProofLoop calls the agent's URL, one turn at a time | yes | full |
| `sdk` | the agent's machine calls ProofLoop | yes | full |
| `trace` | a recording is uploaded or exported | no | recorded only |

- `http` is turn based: ProofLoop sends the task, tool list and results so far; the agent
  answers with tool calls or a final output. No callback address is needed, and it runs inside
  the existing worker.
- `sdk` keeps each open run's world in the memory of the API process. A restart ends open
  runs as invalid. Running several API processes needs a different store.
- Recorded runs have no final state, so state checks cannot pass or fail. ProofLoop does not
  replay a recording to invent one.

### Security

- Outbound agent URLs must be HTTPS and resolve to public addresses, unless the host is listed
  in `ALLOWED_REMOTE_AGENT_HOSTS`. The connection goes to the checked address. Redirects are
  not followed.
- No customer credentials are stored. ProofLoop signs each request with a key derived from its
  own secret, one per agent version; the agent verifies the signature.
- Remote and recorded agents run no code inside ProofLoop, so any project may register them.

### Intelligence layer

- One OpenAI-compatible client (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`,
  `EMBEDDING_MODEL`). This covers Gemini and OpenRouter without a new SDK. Off until configured.
- Retrieval: PostgreSQL full-text search plus cosine similarity over stored vectors, merged by
  reciprocal rank. **pgvector is not installed**, so vectors are ranked in Python. Move to
  pgvector when a project's library grows large.
- Model judgements are advisory only: a `semantic_judgement` check cannot be mandatory and
  cannot change the result of a deterministic check.
- Model explanations must cite recorded events; uncited claims are dropped.
- Generated tests are drafts. A person creates them.
- A model never changes a release status. A stakeholder or admin records the decision.

## Consequences and limits

- Practice worlds are still Python classes, added by projects trusted to run local code.
- OTLP, trace upload and remote versions are self-reported: ProofLoop cannot see their code.

## Revisit when

Several API processes are needed, a knowledge library outgrows in-Python ranking, or an
external company needs to define practice worlds without Python.
