/**
 * Duplicate grouping regressions, built from pairs observed on Ifiok's live
 * dashboard. The TypeScript source is transpiled in memory so these tests run
 * the shipped implementation without adding a test framework.
 *
 * Run: node lib/__tests__/dupes.test.mjs
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import ts from 'typescript'

const here = dirname(fileURLToPath(import.meta.url))
const src = readFileSync(join(here, '../dupes.ts'), 'utf8')
const compiled = ts.transpileModule(src, {
  compilerOptions: {
    module: ts.ModuleKind.ES2022,
    target: ts.ScriptTarget.ES2022,
  },
}).outputText
const mod = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`)
const { canonicalTargetKey, groupNearDuplicates, mergeGroupedJobs, mergeIncoming, assignClusters, planClusterWrites, foldByCluster, applyChanges, byNewest } = mod

let pass = 0, fail = 0
const check = (name, condition, detail = '') => {
  if (condition) { pass++; console.log(`  PASS  ${name}`) }
  else { fail++; console.log(`  FAIL  ${name}${detail ? ` — ${detail}` : ''}`) }
}

let sequence = 0
const job = (overrides = {}) => ({
  id: `fixture:${++sequence}`,
  title: 'Software Engineer Intern',
  company: 'Example',
  location: 'New York, NY',
  url: `https://www.linkedin.com/jobs/view/example-${1000000 + sequence}`,
  search_term: '',
  description: null,
  norm_key: '',
  tier: 'APPLY',
  reason: '',
  status: 'new',
  posted_at: null,
  found_at: new Date(1_700_000_000_000 - sequence * 1000).toISOString(),
  logo_url: null,
  apply_url: null,
  is_easy_apply: false,
  salary: null,
  ...overrides,
})

const grouped = (a, b) => {
  const out = groupNearDuplicates([a, b])
  return out.length === 1 && out[0].duplicates?.length === 1
}

console.log('-- canonical application targets --')
const continentalA = job({
  url: 'https://clr.wd5.myworkdayjobs.com/en-US/clr_careers/job/Oklahoma-City-OK/Data-Analyst-Intern--Summer-2027-_R02591-1',
})
const continentalB = job({
  url: 'https://clr.wd5.myworkdayjobs.com/CLR_Careers/job/Oklahoma-City-OK/Data-Analyst-Intern--Summer-2027-_R02591-1?utm_source=Simplify&ref=Simplify',
})
check('Workday locale and tracking variants share a target',
  canonicalTargetKey(continentalA) === canonicalTargetKey(continentalB))

const chevronA = job({
  url: 'https://chevron.wd5.myworkdayjobs.com/en-US/university/job/Houston/XMLNAME-2026-2027-Software-Engineer-Intern_R000072398-1',
})
const chevronB = job({
  url: 'https://chevron.wd5.myworkdayjobs.com/en-US/jobs/job/Houston/XMLNAME-2026-2027-Software-Engineer-Intern_R000072398',
})
check('Workday generated -1 suffix does not create a new requisition',
  canonicalTargetKey(chevronA) === canonicalTargetKey(chevronB))

const lpl = job({
  url: 'https://lplfinancial.wd1.myworkdayjobs.com/university/job/Fort-Mill/Summer-Intern-2027---Data_R-052914',
})
check('a hyphen inside a Workday requisition is retained as identity',
  canonicalTargetKey(lpl).endsWith(':r052914'), canonicalTargetKey(lpl))

const trackedA = job({ url: 'https://example.com/jobs/42?utm_source=x&ref=Simplify&team=data' })
const trackedB = job({ url: 'https://example.com/jobs/42?team=data&utm_campaign=y' })
check('tracking params are stripped but functional params remain',
  canonicalTargetKey(trackedA) === canonicalTargetKey(trackedB))

console.log('-- confirmed live duplicate families --')
const generalNew = job({
  id: 'gh:4ce8193bde7d3775', company: 'General Matter',
  title: 'Summer 2027 Internship - Software Engineering', location: 'Los Angeles, CA',
  url: 'https://job-boards.greenhouse.io/generalmatter/jobs/5377118008', status: 'new',
})
const generalApplied = job({
  id: 'gh:f933d8b6cce48531', company: 'General Matter',
  title: 'Software Engineering Intern', location: 'LA',
  url: 'https://job-boards.greenhouse.io/generalmatter/jobs/5377118008', status: 'applied',
})
const generalGroup = groupNearDuplicates([generalNew, generalApplied])
check('same Greenhouse target collapses across sections', generalGroup.length === 1)
check('Applied wins over New so the group cannot reappear in To apply',
  generalGroup[0]?.status === 'applied')
check('both source rows remain reachable', generalGroup[0]?.duplicates?.[0]?.id === generalApplied.id)

const liveMerge = mergeGroupedJobs(groupNearDuplicates([generalApplied]), [generalNew])
check('a live LinkedIn duplicate merges into the existing group',
  liveMerge.length === 1 && liveMerge[0]?.duplicates?.length === 1)
check('a live update cannot move an applied group back to To apply',
  liveMerge[0]?.status === 'applied')

const staleSameId = mergeGroupedJobs(
  groupNearDuplicates([{ ...generalApplied, status: 'applied' }]),
  [{ ...generalApplied, status: 'new', title: 'Updated title from stale response' }],
)
check('a stale response for the same id cannot undo Applied',
  staleSameId[0]?.status === 'applied')

check('Continental Workday variants group', grouped(
  job({ ...continentalA, company: 'Continental Resources', title: 'Data Analyst Intern - Summer 2027', location: 'Oklahoma City, OK' }),
  job({ ...continentalB, company: 'Continental Resources', title: 'Data Analyst Intern', location: 'Oklahoma City, OK' }),
))

check('GE direct and LinkedIn title variants group', grouped(
  job({ company: 'GE Aerospace', title: 'Digital Technology Intern - Summer 2027', location: 'Livonia, MI',
    url: 'https://geaerospace.wd5.myworkdayjobs.com/ge_externalsite/job/Livonia/Digital-Technology-Intern---US---Livonia--MI---Summer-2027_R5038079-1' }),
  job({ company: 'GE Aerospace', title: 'Digital Technology Intern – US – Livonia, MI – Summer 2027', location: 'Livonia, MI',
    url: 'https://www.linkedin.com/jobs/view/digital-technology-intern-at-ge-aerospace-4455245573' }),
))

check('Sanmina legal-name variants with the same LinkedIn role group', grouped(
  job({ company: 'SANMINA-SCI TECHNOLOGY INDIA PRIVATE LIMITED', title: 'Platform Engineering Intern', location: 'Huntsville, AL',
    url: 'https://www.linkedin.com/jobs/view/platform-engineering-intern-at-sanmina-sci-4451270277' }),
  job({ company: 'Sanmina', title: 'Platform Engineering Intern', location: 'Huntsville, AL',
    url: 'https://www.linkedin.com/jobs/view/platform-engineering-intern-at-sanmina-4454536970' }),
))

check('WEC/We Energies aliases and overlapping locations group', grouped(
  job({ company: 'We Energies', title: 'Intern - Renewables Data Analytics', location: 'Green Bay, WI',
    url: 'https://www.linkedin.com/jobs/view/intern-renewables-data-analytics-at-we-energies-4453729436' }),
  job({ company: 'WEC Energy Group', title: 'Renewables Data Analytics Intern', location: 'Milwaukee, WI · Green Bay, WI',
    url: 'https://careers.wecenergygroup.com/We_Energies/job/Milwaukee-Intern-Renewables-Data-Analytics-WI-53203/1419740100/?utm_source=Simplify' }),
))

check('Regions compact +1 location can use the Workday path city', grouped(
  job({ company: 'Regions', title: '2027 ETP Intern - Technology - Operations - Digital - and Data - Analytics', location: 'Hoover, AL +1',
    url: 'https://regions.wd5.myworkdayjobs.com/regions_careers/job/Hoover-AL---Riverchase-Operations-Center-Birmingham-AL/ETP_R105426' }),
  job({ company: 'Regions Bank', title: '2027 ETP Intern - Technology, Operations, Digital, and Data - Technology', location: 'Birmingham, AL',
    url: 'https://www.linkedin.com/jobs/view/regions-etp-intern-4456469040' }),
))

console.log('-- false-merge guards --')
check('KeyBank Security and Technology tracks stay separate', !grouped(
  job({ company: 'KeyBank', title: '2027 Summer Key Technology & Services: Security, Business & Strategy Track Internship- Cleveland', location: 'Brooklyn, OH',
    url: 'https://www.linkedin.com/jobs/view/key-security-4454285454' }),
  job({ company: 'KeyBank', title: '2027 Summer Key Technology & Services: Technology Track Internship- Cleveland', location: 'Brooklyn, OH',
    url: 'https://www.linkedin.com/jobs/view/key-technology-4454299332' }),
))

check('American Express AI and Software roles stay separate', !grouped(
  job({ company: 'American Express', title: 'Campus Undergraduate Summer Internship Program - 2027 AI Engineer, Enterprise Technology Services', location: 'Phoenix, AZ',
    url: 'https://www.linkedin.com/jobs/view/amex-ai-4454450161' }),
  job({ company: 'American Express', title: 'Campus Undergraduate Summer Internship Program - 2027 Software Engineer, Enterprise Technology Services', location: 'Phoenix, AZ',
    url: 'https://www.linkedin.com/jobs/view/amex-software-4454456120' }),
))

check('Vanguard Security and Application Development stay separate', !grouped(
  job({ company: 'Vanguard', title: 'College to Corporate IT Internship - Risk & Security - Engineer (NC)', location: 'Charlotte, NC',
    url: 'https://www.linkedin.com/jobs/view/vanguard-security-4455559836' }),
  job({ company: 'Vanguard', title: 'College to Corporate IT Internship - Application Development (NC)', location: 'Charlotte, NC',
    url: 'https://www.linkedin.com/jobs/view/vanguard-app-4455567828' }),
))

check('TikTok Ads and E-Commerce teams stay separate', !grouped(
  job({ company: 'TikTok USDS Joint Venture', title: 'Machine Learning Engineer Intern (Ads) - 2027 Summer', location: 'San Jose, CA',
    url: 'https://www.linkedin.com/jobs/view/tiktok-ads-4456409802' }),
  job({ company: 'TikTok USDS Joint Venture', title: 'Machine Learning Engineer Intern (E-Commerce) - 2027 Summer', location: 'San Jose, CA',
    url: 'https://www.linkedin.com/jobs/view/tiktok-commerce-4456438172' }),
))

check('IBM roles in different cities stay separate', !grouped(
  job({ company: 'IBM', title: 'Data and AI Intern 2027', location: 'Armonk, NY',
    url: 'https://www.linkedin.com/jobs/view/ibm-armonk-4450000001' }),
  job({ company: 'IBM', title: 'Data and AI Intern 2027', location: 'Buffalo, NY',
    url: 'https://www.linkedin.com/jobs/view/ibm-buffalo-4450000002' }),
))

check('Palantir SWE and Forward Deployed SWE stay separate without one target', !grouped(
  job({ company: 'Palantir', title: 'Software Engineer Internship', location: 'Washington, DC',
    url: 'https://jobs.lever.co/palantir/11111111-1111-1111-1111-111111111111' }),
  job({ company: 'Palantir', title: 'Forward Deployed Software Engineer Internship - USG', location: 'Washington, DC',
    url: 'https://www.linkedin.com/jobs/view/palantir-fdse-4450000003' }),
))

/* ── Shared identity contract with the scraper ─────────────────────────────
   scraper/target_key.py ports the DEFINITIVE branches of canonicalTargetKey
   so the notification path can tell that a LinkedIn row, an ats: row and a
   gh: row are one application. Two implementations in two languages drift
   silently, so both assert this same fixture: change the identity here
   without changing target_key.py and scraper/test_target_key.py goes red,
   and vice versa.

   `expected: null` means the case is deliberately NOT definitive -- dupes.ts
   answers with its `url:`/`row:` fallback, which groupNearDuplicates only
   honours behind guardedMetadataMatch, and which Python declines to answer
   at all (returns None) so an unidentifiable row can never suppress another
   row's notification. */
console.log('\n-- shared definitive-key fixture (scraper/target_key.py parity) --')

const fixture = JSON.parse(
  readFileSync(join(here, '../../../fixtures/canonical_target_keys.json'), 'utf8'),
)
check('the shared fixture is not empty', fixture.cases.length > 0)

for (const c of fixture.cases) {
  const row = job({ url: c.url, apply_url: c.apply_url, is_easy_apply: c.is_easy_apply })
  const got = canonicalTargetKey(row)
  if (c.expected === null) {
    check(`${c.name} [ts falls back]`,
      got.startsWith('url:') || got.startsWith('row:'),
      `got ${got}`)
  } else {
    check(c.name, got === c.expected, `expected ${c.expected}, got ${got}`)
  }
}

console.log('\n-- one place written six ways --')
/* Every pair below is one live posting that the dashboard was showing TWICE,
 * and every one was rejected by compatibleLocations alone: the titles already
 * matched. The cell is free text from three different sources, so an exact
 * string compare was never going to hold. */

const twoPlaces = (locA, locB, extra = {}) => grouped(
  job({ id: 'linkedin:1', location: locA, url: 'https://www.linkedin.com/jobs/view/x-1', ...extra }),
  job({ id: 'gh:1', location: locB, apply_url: 'https://jobs.ashbyhq.com/x/abc/application', ...extra }),
)

check('an airport-code city matches its full name (Semgrep)',
  twoPlaces('San Francisco, CA', 'SF'))
check('NYC matches a decorated New York cell (Coinbase)',
  twoPlaces('NYC', 'Hybrid - New York, NY'))
check('a spelled-out state matches its code (Epic Games)',
  twoPlaces('Cary, NC', 'Cary,North Carolina,United States'))
check('a spelled-out state with a country suffix matches too (Waymo)',
  twoPlaces('Mountain View, CA', 'Mountain View, California, USA '))
check('"Greater X Area" is X (Xcel Energy)',
  twoPlaces('Amarillo, TX', 'Greater Amarillo Area'))
check('"X Metropolitan Area" is X (Skillz)',
  twoPlaces('Las Vegas, NV', 'Las Vegas Metropolitan Area'))
check('a list concatenated without a separator still parses (Gen. Dynamics)',
  twoPlaces('Middletown, RI', 'Middletown, RIManassas, VA'))
check('a "+1" suffix does not hide the city it does show (Xcel)',
  twoPlaces('Denver, CO +1', 'Denver Metropolitan Area'))

console.log('\n-- ...without making different places the same --')
/* The whole point of the location guard. 53 live groups are one company
 * advertising one role in several cities, and each is a separate application. */
check('two cities in the same state stay apart (Brunswick)',
  !twoPlaces('Tulsa, OK', 'Champaign, IL'))
check('one city name in two states stays apart',
  !twoPlaces('Columbus, OH', 'Columbus, GA'))
check('a shared state is not a shared city (Leidos)',
  !twoPlaces('Bethesda, MD', 'Annapolis Junction, MD'))
check('coast to coast stays apart (Booz Allen)',
  !twoPlaces('Huntsville, AL', 'Honolulu, HI'))
check('an unknown state cannot contradict, but a different city still does',
  !twoPlaces('Greater Boston Area', 'Portland, ME'))

console.log('\n-- an arrangement is not a place --')
check('"Remote" alone never matches a real city',
  !twoPlaces('Remote', 'Austin, TX'))
check('a country-only cell still matches its twin (Honeywell)',
  twoPlaces('United States', 'United States'))
check('"LA" is Los Angeles, not Louisiana (Apex)',
  twoPlaces('Los Angeles, CA', 'LA'))

console.log('\n-- the company name is not evidence of a location --')
/* compatibleLocations falls back to looking for the city inside the other
 * row's application URL, which is how Graco's "French Lake, MN" meets
 * "Dayton, MN" -- one Workday requisition naming both. But the employer's own
 * name is in every one of its URLs, so a city that IS the employer proves
 * nothing: this merged Corning's Corning NY with its Concord NC posting, and
 * The Hartford's Hartford CT with its Charlotte NC one. */
check('a city that is also the employer does not merge two cities',
  !grouped(
    job({ id: 'linkedin:2', company: 'Corning Incorporated', location: 'Corning, NY',
          url: 'https://www.linkedin.com/jobs/view/corning-tech-analyst-2' }),
    job({ id: 'gh:2', company: 'Corning Incorporated', location: 'Concord, NC',
          apply_url: 'https://corning.wd1.myworkdayjobs.com/corning/job/Concord-NC/Technology-Analyst_R1' }),
  ))
check('...and the same for a one-word employer (The Hartford)',
  !grouped(
    job({ id: 'gh:3', company: 'The Hartford', location: 'Charlotte, NC',
          apply_url: 'https://thehartford.wd5.myworkdayjobs.com/hartford/job/Charlotte-NC/Data-Engineer_R2' }),
    job({ id: 'gh:4', company: 'The Hartford', location: 'Hartford, CT',
          apply_url: 'https://thehartford.wd5.myworkdayjobs.com/hartford/job/Hartford-CT/Data-Engineer_R3' }),
  ))
check('a genuine city named in the other URL still merges (Graco)',
  grouped(
    job({ id: 'linkedin:3', company: 'Graco', location: 'French Lake, MN',
          url: 'https://www.linkedin.com/jobs/view/ai-intern-at-graco-3' }),
    job({ id: 'gh:5', company: 'Graco', location: 'Dayton, MN',
          apply_url: 'https://graco.wd501.myworkdayjobs.com/en-US/graco_career/job/Dayton-Minnesota-USA-French-Lake/AI-Intern_R0023511-1' }),
  ))

console.log('\n-- "Internship" and "Intern" are the same word --')
/* Two otherwise identical titles scored 0.75 containment against a 0.8
 * threshold on this one word alone. scraper/db.py's norm_role has always
 * treated them as one; this is the display side catching up. Mapping beats
 * stripping: measured on the live table, mapping groups 965 pairs and
 * stripping only 887, because a short title loses too much of its signature. */
const twoTitles = (ta, tb) => grouped(
  job({ id: 'linkedin:4', title: ta, location: 'Columbus, OH',
        url: 'https://www.linkedin.com/jobs/view/y-4' }),
  job({ id: 'gh:6', title: tb, location: 'Columbus, OH',
        apply_url: 'https://jobs.ashbyhq.com/y/def/application' }),
)
check('Internship matches Intern (Immuta)',
  twoTitles('Full-Stack Engineering Internship - Summer 2027',
            'Full-Stack Engineering Intern - Summer 2027'))
check('...and with a trailing specialism (Persona AI)',
  twoTitles('Robotics Software Internship, Manipulation',
            'Robotics Software Intern - Manipulation'))
check('but it does not make two different roles one',
  !twoTitles('Cloud Software Engineering Internship',
             'Automated Test Software Engineering Intern'))

console.log('\n-- mergeIncoming regroups only what the batch can touch --')
{
  const acme = job({ id: 'linkedin:9', company: 'Acme Robotics', location: 'Austin, TX',
                     url: 'https://www.linkedin.com/jobs/view/acme-9' })
  const zeta = job({ id: 'gh:9', company: 'Zeta Labs', location: 'Boston, MA',
                     apply_url: 'https://jobs.ashbyhq.com/zeta/aaaa1111-2222-3333-4444-555566667777' })
  const current = groupNearDuplicates([acme, zeta])
  const twin = job({ id: 'gh:10', company: 'Acme Robotics', location: 'Austin, TX',
                     apply_url: 'https://acme.wd1.myworkdayjobs.com/en-US/acme/job/Austin-TX/Software-Engineer-Intern_R1' })
  const merged = mergeIncoming(current, [twin])
  check('the incoming row joins its twin\'s group',
    merged.some((g) => g.id === 'linkedin:9' || g.id === 'gh:10')
    && merged.find((g) => g.duplicates?.length === 1) !== undefined)
  check('an unrelated group is returned as the same object (not regrouped)',
    merged.includes(current.find((g) => g.id === 'gh:9')))
  check('an empty batch returns the same array', mergeIncoming(current, []) === current)

  const applied = { ...acme, status: 'applied' }
  const stale = mergeIncoming([applied], [{ ...acme, status: 'new' }])
  check('a stale "new" for a known id does not undo a more advanced status',
    stale.length === 1 && stale[0].status === 'applied')
}

console.log('\n-- cluster ids: resolved at write time, honoured at read time --')
{
  // Two rows nothing below would pair (different companies, different cities)
  // but which the resolver has already settled as one posting.
  const a = job({ id: 'linkedin:20', company: 'Northwind', location: 'Denver, CO',
                  url: 'https://www.linkedin.com/jobs/view/nw-20', cluster_id: 'gh:21' })
  const b = job({ id: 'gh:21', company: 'Contoso', location: 'Miami, FL',
                  apply_url: 'https://jobs.ashbyhq.com/contoso/bbbb1111-2222-3333-4444-555566667777', cluster_id: 'gh:21' })
  const c = job({ id: 'gh:22', company: 'Fabrikam', location: 'Austin, TX',
                  apply_url: 'https://jobs.ashbyhq.com/fabrikam/cccc1111-2222-3333-4444-555566667777' })
  const out = groupNearDuplicates([a, b, c])
  check('rows sharing a cluster_id are grouped even when the matcher would not pair them',
    out.length === 2 && out.find((g) => g.duplicates?.length === 1) !== undefined)
  check('a row with no cluster_id is matched as before', out.find((g) => g.id === 'gh:22')?.duplicates === undefined)

  const twinA = job({ id: 'linkedin:30', company: 'Graco', location: 'French Lake, MN',
                      url: 'https://www.linkedin.com/jobs/view/ai-intern-at-graco-30',
                      found_at: '2026-11-02T10:00:00.000000+00:00' })
  const twinB = job({ id: 'gh:31', company: 'Graco', location: 'Dayton, MN',
                      apply_url: 'https://graco.wd501.myworkdayjobs.com/en-US/graco_career/job/Dayton-Minnesota-USA-French-Lake/AI-Intern_R0023511-1',
                      found_at: '2026-11-01T10:00:00.000000+00:00' })
  const solo = job({ id: 'gh:32', company: 'Zeta Labs', location: 'Boston, MA',
                     apply_url: 'https://jobs.ashbyhq.com/zeta/dddd1111-2222-3333-4444-555566667777' })
  const assigned = assignClusters([twinA, twinB, solo])
  check('the cluster key is the OLDEST member\'s id', assigned.get('linkedin:30') === 'gh:31' && assigned.get('gh:31') === 'gh:31')
  check('a singleton gets null', assigned.get('gh:32') === null)
  const later = job({ id: 'linkedin:33', company: 'Graco', location: 'French Lake, MN',
                      url: 'https://www.linkedin.com/jobs/view/ai-intern-at-graco-33',
                      found_at: '2026-11-03T10:00:00.000000+00:00' })
  check('a newer member joining does not change the key',
    assignClusters([twinA, twinB, later]).get('linkedin:33') === 'gh:31')

  const plan = planClusterWrites([twinA, { ...twinB, cluster_id: 'gh:31' }, solo])
  check('only rows whose stored value differs are written',
    plan.changed === 1 && plan.writes.length === 1 && plan.writes[0].cluster_id === 'gh:31'
    && plan.writes[0].ids.join() === 'linkedin:30')
  check('clusters are counted once', plan.clusters === 1)
  const stale = planClusterWrites([{ ...solo, cluster_id: 'gone:1' }])
  check('a singleton with a stale key is cleared to null',
    stale.writes.length === 1 && stale.writes[0].cluster_id === null && stale.writes[0].ids.join() === 'gh:32')
  check('a second run plans nothing',
    planClusterWrites([{ ...twinA, cluster_id: 'gh:31' }, { ...twinB, cluster_id: 'gh:31' }, solo]).changed === 0)
}

console.log('\n-- foldByCluster groups by the resolver\'s answer alone --')
{
  // Later job() calls are OLDER (found_at counts down with the sequence).
  const newer = job({ company: 'Acme', title: 'SWE Intern', cluster_id: 'c1', salary: null })
  const older = job({ company: 'Acme Corp', title: 'Software Engineer Intern', cluster_id: 'c1', salary: '$40/hr', status: 'applied' })
  const loner = job({ company: 'Acme', title: 'Data Intern', cluster_id: null })
  const folded = foldByCluster([loner, older, newer])
  check('rows sharing a cluster_id become one group', folded.length === 2, `${folded.length} groups`)
  const g = folded.find((x) => x.duplicates)
  check('the leader is the newest member', g?.id === newer.id)
  check('display fields merge as in groupNearDuplicates: a stated salary beats a blank one', g?.salary === '$40/hr')
  check('the most advanced status wins', g?.status === 'applied')
  check('the singleton is returned as the same object', folded.includes(loner))
  const twinA = job({ url: 'https://example.com/jobs/77?utm_source=x' })
  const twinB = job({ url: 'https://example.com/jobs/77?ref=Simplify' })
  check('control: groupNearDuplicates pairs two rows with one application target', groupNearDuplicates([twinA, twinB]).length === 1)
  check('foldByCluster keeps them apart until the resolver says otherwise', foldByCluster([twinA, twinB]).length === 2)
  check('byNewest sorts newest first, ties by id descending',
    [older, newer].sort(byNewest)[0] === newer
    && byNewest({ found_at: 't', id: 'b' }, { found_at: 't', id: 'a' }) < 0)
}

console.log('\n-- applyChanges: the feed is authoritative and touches only what it must --')
{
  const acme = job({ company: 'Acme', status: 'applied' })
  const beta = job({ company: 'Beta Labs', title: 'Data Intern' })
  const current = groupNearDuplicates([acme, beta])
  const next = applyChanges(current, [{ ...acme, status: 'new' }], [])
  check('an upsert replaces the held row outright, even to a less advanced status',
    next.find((g) => g.id === acme.id)?.status === 'new',
    'Reset to new on another device must come through')
  check('the group the batch cannot touch is the same object',
    next.find((g) => g.id === beta.id) === current.find((g) => g.id === beta.id))
  check('an empty batch returns the same array', applyChanges(current, [], []) === current)
  check('removing an id nobody holds returns the same array', applyChanges(current, [], ['nobody']) === current)

  const lead = job({ company: 'Gamma', url: 'https://gamma.example/jobs/9?ref=a' })
  const dupe = job({ company: 'Gamma', url: 'https://gamma.example/jobs/9?ref=b' })
  const g = groupNearDuplicates([lead, dupe])
  check('control: the two Gamma rows group with the newer one leading', g.length === 1 && g[0].id === lead.id)
  const after = applyChanges(g, [], [lead.id])
  check('removing the leader leaves the duplicate as the row',
    after.length === 1 && after[0].id === dupe.id && !after[0].duplicates)
  check('removing every member empties the list', applyChanges(g, [], [lead.id, dupe.id]).length === 0)

  const held = job({ company: 'Delta Airlines', cluster_id: 'k9', title: 'Flight Software Intern' })
  const twin = job({ company: 'DAL', cluster_id: 'k9', title: 'Embedded Intern', location: 'Atlanta, GA' })
  const joined = applyChanges(groupNearDuplicates([held]), [twin], [])
  check('a row carrying a held cluster_id joins that group with nothing else in common',
    joined.length === 1 && joined[0].duplicates?.length === 1,
    'different company spelling, title, location: only the resolver links them')
  check('mergeIncoming reaches a group through its cluster_id too',
    mergeIncoming(groupNearDuplicates([held]), [twin]).length === 1)
  const fresh = job({ company: 'Epsilon', cluster_id: null })
  const added = applyChanges(current, [fresh], [])
  check('a brand-new row becomes its own group', added.length === 3 && added.some((x) => x.id === fresh.id))
}

console.log(`\n${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
