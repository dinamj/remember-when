-- At most 3 paid day builds per account: since the Google sign-in is public, any
-- Google account can start builds that cost Gemini dollars and Gradium credits.
--
-- One row per login that started a paid build. The API (jobs.py) takes a build from `used` in the same transaction that
-- inserts the job, and only while used < 3 (or unlimited), so two quick starts can't both take the last one. A build
-- whose estimate is $0.00 and 0 credits (all cached) never counts. A paid build that fails before spending anything
-- gives its build back.
--
-- No foreign key to days or jobs on purpose: deleting a day doesn't give builds back. The row goes with its login.
-- unlimited: set by hand for the team's own logins (not in this file).

create table public.paid_builds (
  user_id uuid primary key references auth.users (id) on delete cascade,
  used integer not null default 0 check (used >= 0),
  unlimited boolean not null default false,
  updated_at timestamptz not null default now()
);

comment on table public.paid_builds is 'Paid day builds per login (at most 3 unless unlimited). Read and written only by the API (secret key).';

alter table public.paid_builds enable row level security;
-- No policies, as for the other tables: only the API's secret key reads and writes.
revoke all on table public.paid_builds from anon, authenticated;
