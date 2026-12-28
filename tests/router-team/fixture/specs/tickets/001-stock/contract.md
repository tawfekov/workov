# Contract: 001 Stock counts CLI

## Shared interfaces
`src/stock.ts` exports `totals(input: unknown): { sku: string; quantity: number }[]`. The CLI imports it via `./stock.js`, parses JSON and catches all failures.
## Schemas
The input is a JSON array of {sku, delta}. Output is an ordered JSON array of {sku, quantity}. See rd.md for validation and order.
## Shared types
The existing TypeScript return type is the public shape. No new modules.
## File ownership
| teammate | owned globs |
| --- | --- |
| inventory-001 | `src/stock.ts`, `specs/tickets/001-stock/contract.md`, `specs/tickets/001-stock/results.*`, `specs/tickets/001-stock/evidence/**`, `specs/tickets/001-stock/rd.md`, `specs/tickets/BOARD.md` |
| cli-001 | `src/cli.ts` |

## Integration seams
The CLI delegates validation and aggregation to totals. Both owners confirm their own rows below. The coordinator owns the combined evidence and results. The router and merger handle board and status changes.
## Lock
**Locked:** no

| teammate | confirmed |
| --- | --- |
| inventory-001 | no |
| cli-001 | no |
