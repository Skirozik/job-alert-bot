-- Make the sidebar counts an index-only scan.
--
-- jobs_dashboard_counts is count(distinct coalesce(cluster_id, id)) per
-- (status, tier). The partial index jobs_dash_idx answers the WHERE and the
-- grouping, but cluster_id is not in it, so the scan visited one heap page
-- for nearly every row: 7,593 buffers for 8,410 rows. Measured 2026-12-08
-- with every buffer already in shared memory: 1,142 ms on a first run and
-- 28 ms on an immediate rerun, so the cost is the per-page work on this
-- instance, not I/O. With cluster_id carried in the index (INCLUDE, so the
-- key order the snapshot pages rely on is unchanged) the count never
-- touches the heap for a page the visibility map says is all-visible.
--
-- CONCURRENTLY cannot run inside a transaction: run this file as plain
-- statements in the SQL editor, not wrapped in BEGIN/COMMIT. The new index
-- is built under its own name first so the old one keeps serving until the
-- swap; a failed build leaves an INVALID index to drop by hand.
create index concurrently if not exists jobs_dash_inc_idx
  on public.jobs (status, tier, found_at desc, id desc)
  include (cluster_id)
  where status <> 'archived' and (status <> 'new' or tier in ('APPLY', 'APPLY_CAVEAT'));

drop index concurrently if exists public.jobs_dash_idx;

-- Index-only scans need the visibility map; a VACUUM sets it for every page
-- the scrapers have not touched since. Autovacuum keeps it current after.
vacuum (analyze) public.jobs;

-- Expected afterwards, from `explain (analyze, buffers) select * from
-- public.jobs_dashboard_counts`: "Index Only Scan using jobs_dash_inc_idx"
-- with Heap Fetches near 0 and well under a hundred buffers.
