-- The change feed carries jobs.terms, so a row that changes reaches the
-- dashboard with the terms its tracker lists, as the page snapshot already does
-- (web/lib/jobQueries.ts COLS_FULL).
--
-- Requires migrations/20261218_jobs_terms.sql. Apply only to a project that has
-- that column (the original one). A project without it keeps the previous
-- function: its rows arrive with no `terms` key, which the dashboard treats as
-- "no terms", the same as a null.
--
-- Same body as 20261215_dashboard_change_feed.sql apart from the terms column.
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
           j.apply_url, j.is_easy_apply, j.salary, j.logo_url, j.suggested_resume, j.cluster_id, j.terms,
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
          'logo_url', logo_url, 'suggested_resume', suggested_resume, 'cluster_id', cluster_id,
          'terms', terms)
        else jsonb_build_object('id', touched_id, 'removed', true)
        end)
        from rows_out
       where present or seen_before), '[]'::jsonb))
    into result;
  return result;
end
$$;

revoke all on function public.dashboard_changes(text, bigint, int) from public, anon, authenticated;
grant execute on function public.dashboard_changes(text, bigint, int) to service_role;
