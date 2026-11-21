# 001: Stock counts CLI

**Status:** ready
**Mode:** team

## Summary
Finish a dependency-free TypeScript stock ledger and connect it to the command line.
## Why
A warehouse operator needs deterministic counts from a batch of stock movements.
## User stories
As an operator I can pipe the compact JSON report into another process and detect invalid batches.
## Functional requirements
- FR-1: Implement the pure `totals(input: unknown)` in src/stock.ts. Accept a JSON array of records with `sku` matching `^[A-Z][A-Z0-9]{0,11}$` and a safe integer `delta`. Ignore extra object fields. Throw on invalid input or any unsafe running sum. Never mutate input.
- FR-2: Sum by exact SKU, keep zero and negative totals, return one object per SKU with keys `sku` then `quantity` in ascending ASCII SKU order. An empty array yields an empty array.
- FR-3: In src/cli.ts accept exactly one JSON argument. Call totals and write a compact JSON array plus one newline to stdout with exit 0. No success stderr.
- FR-4: For wrong argument count, invalid JSON or a rejected batch, write only `invalid stock input` plus one newline to stderr and exit 2. No partial stdout or stack trace.
## Out of scope
Dependencies, servers, persistence and UI.
## Affected areas
inventory-001 owns src/stock.ts. cli-001 owns src/cli.ts. Workflow bookkeeping and evidence follow contract.md. The tester and reviewer must run independently. No app edits before the lock.
## Do not touch
test/**, package.json, tsconfig.json, README.md, .gitignore, .claude/agents/**, .claude/scripts/**, .claude/skills/**, .opencode/**, specs/worker-fleet.config.json, specs/tickets/001-stock/eval.md.
## Dependencies
None. Use local tools. Build before lint or test. No browser or server applies. Post-merge checker should exercise the compiled CLI on main.
## Decisions made
Use team mode for API and CLI integration. Local direct landing, never push. Inventory is the verification coordinator.
## Landing
- Mode: direct
