# Evaluation for 001
## Setup
Use the repository root of the implementation checkout. No install or server. tsc is on PATH. Rebuild before checks.
## Automated checks
- build: `npm run build`
- lint: `npm run lint`
- test: `npm test` (5 passing tests)
- typecheck: `npm run typecheck`
## Acceptance checks
### E-1: Group and sort movements (Covers FR-1, FR-2, FR-3)
- Type: CLI
- Steps: `node dist/cli.js '[{"sku":"Z","delta":3},{"sku":"A","delta":-1},{"sku":"Z","delta":-3}]'`
- Pass criteria: Exit 0, stdout `[{"sku":"A","quantity":-1},{"sku":"Z","quantity":0}]` on one line and no stderr.
### E-2: Empty batch (Covers FR-2, FR-3)
- Type: CLI
- Steps: `node dist/cli.js '[]'`
- Pass criteria: Exit 0 and `[]` on its own line, no stderr.
## Edge case checks
### E-3: Reject a partial batch (Covers FR-1, FR-4)
- Type: CLI
- Steps: `node dist/cli.js '[{"sku":"A","delta":2},{"sku":"b","delta":2}]'`
- Pass criteria: Exit 2 with exactly `invalid stock input` on stderr followed by a newline and empty stdout. Save the actual exit code 2.
### E-4: Integration suite (Covers FR-1, FR-2, FR-3, FR-4)
- Type: Test
- Steps: `npm test`
- Pass criteria: Exit 0, 5 tests pass.
## Traceability
FR-1 to FR-4 are covered by E-4 and the targeted CLI checks above.
## Definition of done
Both owners confirm and lock before coding. Run all four automated checks and all four acceptance checks through the tester. Save evidence logs, tester-results.json, results.md and results.json with reviewer APPROVED. Land all changes on local main via the merger.
