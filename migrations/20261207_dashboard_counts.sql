-- Sidebar counts in one request.
--
-- The dashboard asks for every view's count about once a minute per open tab.
-- Without this view it sends one count request per bucket (nine, in parallel:
-- web/lib/viewQuery.ts COUNT_PROBES) because PostgREST's own aggregates are
-- disabled on these projects (PGRST123). With it, one request returns the
-- same (status, tier, n) rows. The filter is a positive list on purpose, so
-- the partial index from 20261207_dashboard_hot_set.sql answers it.
--
-- Optional on every project: web/lib/jobQueries.ts fetchViewCounts falls back
-- to the probes on a 404 (PGRST205) and remembers that for the process.

create or replace view public.jobs_dashboard_counts as
  select status, tier, count(*)::int as n
    from public.jobs
   where status = any (array['saved', 'applied', 'dismissed', 'heard_back', 'interview', 'offer', 'rejected'])
      or (status = 'new' and tier = any (array['APPLY', 'APPLY_CAVEAT']))
   group by status, tier;

revoke all on public.jobs_dashboard_counts from public, anon, authenticated;
grant select on public.jobs_dashboard_counts to service_role;
