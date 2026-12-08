-- The dashboard's change feed: "what changed since I last looked", answered as
-- the current state of each changed row.
--
-- The browser keeps a replica of the working set (every row the dashboard can
-- show, about 8k) in IndexedDB, paints from it on open, and then asks this
-- function for the rows that changed since its cursor. Nothing else is ever
-- downloaded after the first visit, and a status changed on another device, a
-- PENDING->APPLY promotion or an archive all arrive the same way a new row
-- does -- the found_at poll this replaces could see none of them.
--
-- WHY THE CURSOR IS A TRANSACTION ID, NOT A SEQUENCE NUMBER. seq is assigned
-- when a row is inserted, inside a transaction that may commit later than a
-- transaction that took a higher seq. A reader that advances its cursor to
-- the highest seq it has seen skips the late one forever. The classic fix:
-- order the log by (xid, seq), and never read past the oldest transaction
-- still in progress (pg_snapshot_xmin). Every event below that horizon is
-- committed and visible; anything above it waits for the next poll.
--
-- Optional on every project: the dashboard detects a missing function
-- (PGRST202) and falls back to polling by found_at, which only sees new rows.
-- Requires migrations/20261214_job_events_and_clusters.sql.

alter table public.job_events
  add column if not exists xid xid8 not null default pg_current_xact_id();

-- The feed's scan: (xid, seq) >= cursor and xid < horizon, in order.
create index if not exists job_events_xid_seq_idx on public.job_events (xid, seq);

-- p_xid / p_seq: the cursor the previous call returned ("<xid>:<seq>", split
-- by the caller), or null to ask where the log is now before taking a
-- snapshot. Returns {cursor, rows, more}. A row is the dashboard's columns
-- when the job is in the working set, and {id, removed: true} when it was
-- deleted or has left the working set (archived, re-tiered). Inserts of rows
-- that are outside the set are skipped: nothing can be holding them.
create or replace function public.dashboard_changes(
  p_xid text default null,
  p_seq bigint default 0,
  p_limit int default 500
) returns jsonb
language plpgsql
stable
set search_path = public
as $$
declare
  horizon   xid8 := pg_snapshot_xmin(pg_current_snapshot());
  since_xid xid8;
  since_seq bigint := coalesce(p_seq, 0);
  lim       int := greatest(1, least(coalesce(p_limit, 500), 2000));
  result    jsonb;
begin
  if p_xid is null or p_xid = '' then
    -- "Where is the log now?" Everything committed before this call has an
    -- xid below the horizon and is therefore in any snapshot taken after it;
    -- everything at or above it will be replayed. Idempotent either way.
    return jsonb_build_object('cursor', horizon::text || ':0', 'rows', '[]'::jsonb, 'more', false);
  end if;
  since_xid := p_xid::xid8;

  with ev as (
    select e.xid, e.seq, e.job_id, e.op
      from job_events e
     where (e.xid, e.seq) >= (since_xid, since_seq)
       and e.xid < horizon
     order by e.xid, e.seq
     limit lim + 1
  ),
  batch as (
    select * from ev order by xid, seq limit lim
  ),
  touched as (
    -- One row per job however many times it changed in the batch. A job that
    -- was only ever inserted in this batch and is outside the set is skipped.
    select job_id, bool_or(op <> 'insert') as seen_before
      from batch
     group by job_id
  ),
  rows_out as (
    select (j.id is not null
            and j.status <> 'archived'
            and (j.status <> 'new' or j.tier in ('APPLY', 'APPLY_CAVEAT'))) as present,
           t.seen_before,
           j.id as job_id, j.title, j.company, j.location, j.url, j.tier, j.reason, j.status, j.found_at,
           j.apply_url, j.is_easy_apply, j.salary, j.logo_url, j.suggested_resume, j.cluster_id,
           t.job_id as touched_id
      from touched t
      left join jobs j on j.id = t.job_id
  )
  select jsonb_build_object(
    'cursor', coalesce(
      (select xid::text || ':' || (seq + 1)::text from batch order by xid desc, seq desc limit 1),
      since_xid::text || ':' || since_seq::text),
    'more', (select count(*) from ev) > lim,
    'rows', coalesce((
      select jsonb_agg(
        case when present then jsonb_build_object(
          'id', job_id, 'title', title, 'company', company, 'location', location, 'url', url,
          'tier', tier, 'reason', reason, 'status', status, 'found_at', found_at,
          'apply_url', apply_url, 'is_easy_apply', is_easy_apply, 'salary', salary,
          'logo_url', logo_url, 'suggested_resume', suggested_resume, 'cluster_id', cluster_id)
        else jsonb_build_object('id', touched_id, 'removed', true)
        end)
        from rows_out
       where present or seen_before), '[]'::jsonb))
    into result;
  return result;
end
$$;

-- Service role only: the dashboard's server routes call it with the persona's
-- service key. Nothing browser-side can reach it.
revoke all on function public.dashboard_changes(text, bigint, int) from public, anon, authenticated;
grant execute on function public.dashboard_changes(text, bigint, int) to service_role;

-- The counts view, with its predicate written EXACTLY as the partial index's
-- (migrations/20261207_dashboard_hot_set.sql). The earlier spelling
-- (status = any(...) or (status = 'new' and tier = any(...))) describes the
-- same rows, but the planner could only prove it implied the index predicate
-- loosely and kept a per-row filter; measured 2026-12-08, 1,918 ms against
-- 30 ms for the same 8,409 rows once the filter was gone.
create or replace view public.jobs_dashboard_counts as
  select status, tier, count(distinct coalesce(cluster_id, id))::int as n
    from public.jobs
   where status <> 'archived' and (status <> 'new' or tier in ('APPLY', 'APPLY_CAVEAT'))
   group by status, tier;
revoke all on public.jobs_dashboard_counts from public, anon, authenticated;
grant select on public.jobs_dashboard_counts to service_role;
