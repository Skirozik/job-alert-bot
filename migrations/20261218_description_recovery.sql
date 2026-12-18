-- Where a row's description came from, or why it has none.
--
-- Until now a row without a description said nothing about why: the fetch
-- logged at DEBUG, non-200 answers returned None, and the verdict looked the
-- same as one made from a full posting. These columns let description recovery
-- (scraper/description_recovery.py) try a row a bounded number of times, stop
-- for good on a permanent failure, and report what is failing.
--
--   description_status    NULL                   never looked at by recovery
--                         'awaiting'             parked PENDING until the PC reads it
--                         'recovered'            read; queued for the normal reclassification
--                         'recovered_hold'       read for a row found before recovery
--                                                started; waits for reclassify_recovered.py
--                         'reclassified'         recovered_hold, then re-judged
--                         'held_star'            re-judged as a new gold star inside the
--                                                apply agent's window; waits for the owner
--                         'temporary:<why>'      will be tried again (429, 5xx, timeout)
--                         'closed:<why>'         404/410 or a "no longer available" page
--                         'blocked:<why>'        401/403 from every network that tried
--                         'unsupported:<host>'   no reader for this site
--                         'parse_failed:<host>'  page read, no posting text in it
--                         'invalid:<why>'        text came back but failed the quality check
--                         'gave_up:<why>'        temporary too many times
--   description_attempts  reads tried
--   description_checked_at last read
--
-- Nullable, no defaults: adding them rewrites nothing. The scraper's insert
-- path does not set them.
alter table public.jobs add column if not exists description_status text;
alter table public.jobs add column if not exists description_attempts smallint;
alter table public.jobs add column if not exists description_checked_at timestamptz;

-- reclassify_recovered.py and the reports select by description_status; without
-- an index that is a full scan and hit the statement timeout (2026-12-18). Only
-- rows recovery has touched carry a status, so the partial index stays small.
-- CONCURRENTLY: run outside a transaction.
create index concurrently if not exists jobs_description_status_idx
  on public.jobs (description_status, found_at desc) where description_status is not null;
