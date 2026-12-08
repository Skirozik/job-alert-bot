-- An append-only change log for jobs, and a stored answer to "which rows are
-- the same posting".
--
-- job_events: every insert, update and delete of a jobs row, in commit order.
-- Two readers consume it:
--   1. web/scripts/resolve_clusters.mjs, which clusters each new posting
--      against the rows it could pair with and writes jobs.cluster_id, so the
--      dashboard's pairwise matching runs once per row at write time instead
--      of on every page open (measured 1.4-2.5 s over the old 7-9k rows).
--   2. (next) the dashboard's change feed, which replaces the found_at delta
--      poll: found_at cannot see a status change, a PENDING->APPLY promotion
--      or an archive, and the dashboard currently guesses at those from the
--      sidebar counts.
--
-- Optional on every project: the dashboard and the resolver both detect the
-- missing table/column (PGRST205 / 42703) and fall back to read-time grouping.

create table if not exists public.job_events (
  seq    bigint generated always as identity primary key,
  job_id text not null,
  op     text not null check (op in ('insert', 'update', 'delete')),
  at     timestamptz not null default now()
);

-- The feed is read as "seq > cursor"; the primary key answers that.
-- A reader that joins back to jobs looks rows up by id.
create index if not exists job_events_job_id_idx on public.job_events (job_id);

create or replace function public.jobs_log_event() returns trigger
language plpgsql as $$
begin
  if tg_op = 'INSERT' then
    insert into public.job_events (job_id, op) values (new.id, 'insert');
    return new;
  elsif tg_op = 'UPDATE' then
    -- The scrapers re-upsert rows they already hold; a no-op update is not
    -- a change and must not churn the log.
    if old.* is distinct from new.* then
      insert into public.job_events (job_id, op) values (new.id, 'update');
    end if;
    return new;
  else
    insert into public.job_events (job_id, op) values (old.id, 'delete');
    return old;
  end if;
end
$$;

drop trigger if exists jobs_log_event on public.jobs;
create trigger jobs_log_event
  after insert or update or delete on public.jobs
  for each row execute function public.jobs_log_event();

-- Only the service role reads or writes the log (the scrapers, the resolver
-- and the dashboard's server routes). Nothing browser-side touches it.
revoke all on public.job_events from public, anon, authenticated;
grant select, insert, delete on public.job_events to service_role;

-- The resolver's answer: the id of the cluster's oldest member, null when the
-- row is a singleton (or has not been looked at yet; the two are not
-- distinguished, and the dashboard treats both as "match at read time").
alter table public.jobs add column if not exists cluster_id text;
create index if not exists jobs_cluster_idx on public.jobs (cluster_id) where cluster_id is not null;

-- Sidebar counts become cluster counts: a posting that arrived from three
-- sources is one row on the dashboard and should be one in the count.
create or replace view public.jobs_dashboard_counts as
  select status, tier, count(distinct coalesce(cluster_id, id))::int as n
    from public.jobs
   where status = any (array['saved', 'applied', 'dismissed', 'heard_back', 'interview', 'offer', 'rejected'])
      or (status = 'new' and tier = any (array['APPLY', 'APPLY_CAVEAT']))
   group by status, tier;
revoke all on public.jobs_dashboard_counts from public, anon, authenticated;
grant select on public.jobs_dashboard_counts to service_role;

-- Retention. The log only needs to outlive its slowest reader (a dashboard
-- tab left open for a day; a resolver run that was late). Thirty days is
-- generous. pg_cron is available but not enabled on the project; enable it in
-- Database -> Extensions and run the schedule below, or run the delete by hand
-- now and then. Nothing breaks if it is never run: the table just grows by a
-- few thousand short rows a day.
--   create extension if not exists pg_cron;
--   select cron.schedule('job_events_retention', '17 4 * * *',
--     $$delete from public.job_events where at < now() - interval '30 days'$$);
