import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const sourcePath = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../src/pages/SellerDashboard.jsx')
const source = fs.readFileSync(sourcePath, 'utf8')

test('mobile seller product hide requests confirmation before mutation', () => {
  assert.match(
    source,
    /className="ghostDanger smallBtn" onClick=\{\(\) => setPendingHide\(product\)\}/,
  )
  assert.doesNotMatch(
    source,
    /className="ghostDanger smallBtn" onClick=\{\(\) => destroy\(product\)\}/,
  )
})
