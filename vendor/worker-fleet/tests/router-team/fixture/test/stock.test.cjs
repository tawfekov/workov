const test = require('node:test')
const assert = require('node:assert/strict')
const {spawnSync} = require('node:child_process')
const {totals} = require('../dist/stock.js')
const cli = (...args) => spawnSync(process.execPath, ['dist/cli.js', ...args], {encoding:'utf8'})

test('groups by exact SKU in ASCII order and retains zero', () => {
  const values = [{sku:'Z',delta:3},{sku:'A2',delta:-2},{sku:'Z',delta:-3}]
  const json = JSON.stringify(values)
  assert.deepEqual(totals(values), [{sku:'A2',quantity:-2},{sku:'Z',quantity:0}])
  assert.equal(JSON.stringify(values),json)
})
test('empty arrays are valid', () => assert.deepEqual(totals([]),[]))
test('rejects invalid input without partial results', () => {
  for (const x of [null,{},'x',[null],[{sku:'',delta:1}],[{sku:'A',delta:1.2}],
    [{sku:'B',delta:'5'}],[{sku:'z',delta:1}],[{sku:'A',delta:1},{sku:'A',delta:true}]]) {
    assert.throws(() => totals(x))
  }
})
test('CLI emits only one compact JSON line', () => {
  const p = cli('[{"sku":"B","delta":3},{"sku":"A","delta":2},{"sku":"B","delta":-1}]')
  assert.equal(p.status,0)
  assert.equal(p.stderr,'')
  assert.equal(p.stdout,'[{"sku":"A","quantity":2},{"sku":"B","quantity":2}]\n')
})
test('CLI rejects bad JSON, invalid data and wrong argument counts', () => {
  for (const args of [[],['['],['{}'],['[]','[]'],['[{"sku":"a","delta":3}]']]) {
    const p = cli(...args)
    assert.equal(p.status,2)
    assert.equal(p.stdout,'')
    assert.equal(p.stderr,'invalid stock input\n')
  }
})
