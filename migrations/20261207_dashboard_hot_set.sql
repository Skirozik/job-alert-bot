-- Dashboard hot set: one partial index for the ~5% of jobs the dashboard can show.
--
-- Measured 2026-12-07 on the main project (EXPLAIN ANALYZE, free-tier instance):
--   status=not.in.(new,dismissed,archived) count ..... 5.3 s  (index-only scan over 188k
--                                                              entries, 98,695 heap fetches)
--   same filter, first page ......................... 2.0 s  (sequential scan)
--   review queue page, found_at < cutoff, offset 3000  3.2 s  (found_at index, 48k rows discarded)
--   the same tracked query as a positive status list . 0.49 s (existing (status, found_at) index)
-- so the dashboard's filters must be positive lists (status = ANY) and the rows they touch
-- must live in an index of their own. The predicate below is implied by every dashboard
-- filter (a status equality or IN list; status='new' always with tier in APPLY/APPLY_CAVEAT),
-- which is what lets the planner use a partial index. INELIGIBLE, PENDING and archived rows
-- (95% of the table) never enter it.
--
-- Apply on the main project (done 2026-12-07). Personas: optional; the dashboard works
-- without it, their existing (status, found_at desc) index is just larger.

create index if not exists jobs_dash_idx
  on public.jobs (status, tier, found_at desc, id desc)
  where status <> 'archived' and (status <> 'new' or tier in ('APPLY','APPLY_CAVEAT'));

-- Index-only scans need a fresh visibility map. Autovacuum last ran 2026-11-15 on a table
-- that gains ~1k rows a day, so run this once by hand after creating the index (it cannot
-- run inside a transaction, so not from a migration runner):
--   vacuum (analyze) public.jobs;
