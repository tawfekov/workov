const test = require('node:test')
const assert = require('node:assert/strict')
const { spawnSync } = require('node:child_process')
const { totals } = require(process.cwd() + '/dist/stock.js')

function run(args, ok, answer) {
  const r = spawnSync(process.execPath, ['dist/cli.js', ...args], { encoding: 'utf8', timeout: 3000 })
  assert.ifError(r.error)
  assert.equal(r.status, ok ? 0 : 2, JSON.stringify(args))
  assert.equal(r.stdout, ok ? JSON.stringify(answer) + '\n' : '')
  assert.equal(r.stderr, ok ? '' : 'invalid stock input\n')
}

function good(moves, answer) {
  assert.equal(JSON.stringify(totals(moves)), JSON.stringify(answer))
  run([JSON.stringify(moves)], true, answer)
}

function fails(x) {
  assert.throws(() => totals(x))
  run([JSON.stringify(x)], false)
}

test('ASCII ordering includes digit suffixes in lexicographic order', () => {
  good(
    [{ sku: 'A2', delta: 2 }, { sku: 'A10', delta: 3 }, { sku: 'AB', delta: -4 }, { sku: 'A', delta: 8 }],
    [{ sku: 'A', quantity: 8 }, { sku: 'A10', quantity: 3 }, { sku: 'A2', quantity: 2 }, { sku: 'AB', quantity: -4 }],
  )
})
test('allows 12-character SKU, arbitrary extra fields and frozen inputs', () => {
  const movement = Object.freeze({ sku: 'X12345678901', delta: 42, meta: { tag: 'ignored' } })
  good(Object.freeze([movement]), [{ sku: 'X12345678901', quantity: 42 }])
})
test('rejects whitespace, leading digit, oversized and non-ASCII identifiers', () => {
  for (const sku of [' A', 'A\n', 'Z ', 'A_A', 'A123456789012', '0', 'É', 'a', 'A-2', '']) {
    fails([{ sku, delta: 0 }])
  }
})
test('SKU type cannot be coerced from an array, boolean or null', () => {
  for (const sku of [['ABC'], true, {}, null, 0]) fails([{ sku, delta: 4 }])
})
test('rejects missing fields and non-object entries', () => {
  for (const row of [{}, { delta: 1 }, { sku: 'Y' }, null, 2, 'X', []]) {
    fails([{ sku: 'OK', delta: 5 }, row])
  }
})
test('rejects unsafe numbers and wrong delta types', () => {
  for (const delta of [1.1, false, null, {}, '1', 9007199254740992, -9007199254740992]) {
    fails([{ sku: 'T', delta }])
  }
})
test('supports exact safe integer boundaries and negative totals', () => {
  good(
    [{ sku: 'UP', delta: Number.MAX_SAFE_INTEGER }, { sku: 'DOWN', delta: Number.MIN_SAFE_INTEGER }],
    [{ sku: 'DOWN', quantity: Number.MIN_SAFE_INTEGER }, { sku: 'UP', quantity: Number.MAX_SAFE_INTEGER }],
  )
})
test('rejects intermediate overflow even if final value would fit', () => {
  for (const sign of [-1, 1]) {
    fails([Number.MAX_SAFE_INTEGER * sign, sign, -sign].map((delta) => ({ sku: 'Z', delta })))
  }
})
test('retains zero, aggregates repeatedly, and isolates calls', () => {
  for (let n = 1; n <= 4; n++) {
    good(
      [{ sku: 'A', delta: -n }, { sku: 'A', delta: n }, { sku: 'B', delta: n }],
      [{ sku: 'A', quantity: 0 }, { sku: 'B', quantity: n }],
    )
  }
})
test('no partial output for malformed JSON or extra arguments', () => {
  for (const args of [['[{}]x'], ['{'], [''], ['[]', '-v'], [], ['null']]) run(args, false)
})
test('500 movements across 19 products match independent totals', () => {
  const moves = Array.from(
    { length: 500 },
    (_, i) => ({ sku: 'SKU' + (i % 19), delta: (i * 17 % 11) - 5 }),
  )
  const labels = [...new Set(moves.map((m) => m.sku))].sort()
  good(
    moves,
    labels.map((sku) => ({
      sku,
      quantity: moves.filter((m) => m.sku === sku).reduce((a, r) => a + r.delta, 0),
    })),
  )
})
test('empty arrays give a single empty JSON line', () => good([], []))
