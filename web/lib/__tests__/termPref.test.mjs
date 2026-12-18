/**
 * Spring / January starts, and their parity with scraper/term_pref.py.
 * Every `cases` entry in lib/term_rules.json is asserted here AND in
 * scraper/test_term_pref.py.
 *
 * Run: node lib/__tests__/termPref.test.mjs
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import ts from 'typescript'

const here = dirname(fileURLToPath(import.meta.url))
const src = readFileSync(join(here, '../termPref.ts'), 'utf8')
const compiled = ts.transpileModule(
  src.replace(/import type \{ Job \} from '@\/types\/job'\n/, ''),
  { compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 } },
).outputText
const { preferredStart } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`)

let pass = 0, fail = 0
const check = (name, cond, detail = '') => {
  if (cond) { pass++; console.log(`  PASS  ${name}`) }
  else { fail++; console.log(`  FAIL  ${name}${detail ? ` — ${detail}` : ''}`) }
}

const rules = JSON.parse(readFileSync(join(here, '../term_rules.json'), 'utf8'))
check('the fixture has cases', rules.cases.length > 0)
for (const c of rules.cases) {
  const got = preferredStart({ title: c.title, terms: c.terms, description: c.description })
  check(c.name, got === c.expected, `expected ${c.expected}, got ${got}`)
}

console.log(`\n${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
