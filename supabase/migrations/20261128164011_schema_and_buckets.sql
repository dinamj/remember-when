-- Step 1 of the Supabase move: the app's tables and its two storage buckets.
--
-- Access model: the browser only signs in with Supabase Auth. All data goes through our FastAPI, which uses the
-- secret key (role service_role, which bypasses RLS). So every table has RLS on and no policies at all, and the
-- Data API roles anon and authenticated get no privileges on them: even with the publishable key and a signed-in
-- (also anonymous) user, the Data API and GraphQL return nothing.
--
-- Ids stay the app's short text ids (day "berlin-test-day-cm9n", person "mia", photo "mia/IMG_0001.jpg", job
-- 12 hex characters), so URLs don't change. Day and person ids are also folder names, hence the checks.

-- ------------------------------------------------------------------ days
create table public.days (
  id text primary key
    check (id ~ '^[a-z0-9][a-z0-9-]{0,63}$'),
  name text not null check (btrim(name) <> ''),
  date date not null,
  genre text not null,
  -- The user who created the day; only they may build. "restrict": a host's login can't be deleted while their day
  -- exists (delete the day first), so a day never loses its host by accident.
  host_user uuid not null references auth.users (id) on delete restrict,
  -- The host's people row (the API's "host_person"), set once the host has added themselves. The foreign key to
  -- people is added below, after that table exists.
  host_person text,
  -- The secret in the invite link (/d/<day id>/join?t=<token>), at least 128 random bits made by the API.
  invite_token text not null unique check (char_length(invite_token) >= 22),
  created_at timestamptz not null default now()
);

comment on table public.days is 'One day out: the group''s shared photo pool and its episode. Read and written only by the API (secret key).';

create index days_host_user_idx on public.days (host_user);

-- ------------------------------------------------------------------ people
create table public.people (
  day_id text not null references public.days (id) on delete cascade,
  id text not null check (id ~ '^[a-z0-9][a-z0-9-]{0,63}$'),
  -- The person's login. Null for people without one (the made-up Berlin test people, days moved from disk).
  -- "set null": deleting a login keeps the person's name and photos in the day.
  user_id uuid references auth.users (id) on delete set null,
  name text not null check (btrim(name) <> ''),
  pronouns text,
  color text not null,                    -- a key of the people palette (shared/people-palette.js), e.g. "coral"
  selfie_path text check (selfie_path !~ '(^/|\.\.)'),   -- in the photos bucket: <day>/selfies/<person>.jpg
  face_consent boolean not null default false,
  -- Order of joining (SQLite's rowid before): people.json and the Room list keep this order.
  seq bigint generated always as identity,
  created_at timestamptz not null default now(),
  primary key (day_id, id),
  unique (day_id, user_id),               -- one person per login and day
  unique (day_id, color),                 -- a colour is taken once per day
  constraint people_selfie_needs_consent check (selfie_path is null or face_consent)   -- a selfie is only kept with consent to face matching
);

comment on table public.people is 'The people of a day. Read and written only by the API (secret key).';

-- (day_id, ...) foreign key and order: covered by the primary key and unique (day_id, user_id).
create index people_user_id_idx on public.people (user_id);   -- the user_id foreign key, and "my days"

alter table public.days
  add constraint days_host_person_fkey foreign key (id, host_person)
  references public.people (day_id, id) on delete set null (host_person);
-- The primary key on days.id already finds the row; this index only keeps the advisors' foreign-key check quiet
-- (days stay few, so it costs next to nothing).
create index days_host_person_idx on public.days (id, host_person);

-- ------------------------------------------------------------------ photos
create table public.photos (
  day_id text not null references public.days (id) on delete cascade,
  id text not null,                       -- "<person>/<file>", e.g. "mia/IMG_0001.jpg"
  person_id text not null,
  path text not null check (path !~ '(^/|\.\.)'),   -- in the photos bucket: <day>/photos/<person>/<file>.jpg
  -- When the photo was taken: the instant, for sorting. Null when the photo has no time.
  taken_at timestamptz,
  -- The photo's own UTC offset in minutes (EXIF OffsetTimeOriginal), so the API can give the local time back as
  -- today ("2025-06-14T13:05:00+02:00"). Null with a time: the camera gave no offset, and taken_at holds the
  -- camera's wall clock as if it were UTC (the API returns it without an offset, as today).
  taken_offset_min smallint check (taken_offset_min between -1080 and 1080),
  lat double precision check (lat between -90 and 90),
  lng double precision check (lng between -180 and 180),
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),   -- of the stored file
  created_at timestamptz not null default now(),
  primary key (day_id, id),
  foreign key (day_id, person_id) references public.people (day_id, id) on delete cascade,
  unique (day_id, sha256),                -- the same photo twice in a day is a duplicate
  constraint photos_id_check check (id ~ '^[a-z0-9][a-z0-9-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*$' and id like person_id || '/%'),
  constraint photos_lat_lng_together check ((lat is null) = (lng is null)),
  constraint photos_offset_needs_time check (taken_offset_min is null or taken_at is not null)
);

comment on table public.photos is 'The photos of a day, one row per stored file. Read and written only by the API (secret key).';

create index photos_day_person_idx on public.photos (day_id, person_id);   -- the people foreign key, and photo counts

-- ------------------------------------------------------------------ jobs
create table public.jobs (
  id text primary key check (id ~ '^[0-9a-f]{12}$'),
  day_id text not null references public.days (id) on delete cascade,
  kind text not null default 'build' check (kind in ('build')),
  status text not null check (status in ('queued', 'running', 'done', 'error')),
  progress jsonb not null default '{}'::jsonb,   -- genre, blocked, steps: what the Build screen polls
  error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

comment on table public.jobs is 'Build jobs and their progress. Read and written only by the API (secret key).';

-- The day's latest job (the Build screen, the built genre); also covers the day_id foreign key.
create index jobs_day_created_idx on public.jobs (day_id, created_at desc);

-- At most one build at a time per day, also if two requests race: a second build would pay twice.
create unique index jobs_one_active_per_day_idx on public.jobs (day_id) where status in ('queued', 'running');

-- ------------------------------------------------------------------ access
alter table public.days enable row level security;
alter table public.people enable row level security;
alter table public.photos enable row level security;
alter table public.jobs enable row level security;

-- No policies, on purpose: anon and authenticated see no rows. The API's secret key bypasses RLS.
-- Belt and braces: also take away the Data API's table privileges from anon and authenticated (Supabase grants
-- them on new tables in public by default), so a mistaken policy later still exposes nothing; the Data API then
-- answers "permission denied" instead of an empty list. service_role keeps its privileges: that's the API.
revoke all on table public.days, public.people, public.photos, public.jobs from anon, authenticated;
revoke all on sequence public.people_seq_seq from anon, authenticated;

-- ------------------------------------------------------------------ storage
-- Both buckets private; no policies on storage.objects, so only the secret key reads or writes. The browser gets
-- photos through short-lived signed URLs made by the API.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values
  -- <day>/photos/<person>/<file>.jpg, <day>/selfies/<person>.jpg, <day>/thumbs/...: the API stores 1024 px JPEGs
  -- (about 160 KB); the limit only stops misuse.
  ('photos', 'photos', false, 5242880, array['image/jpeg']),
  -- <day>/out/...: the pipeline's out/ folder (cached Gemini results, map, episodes). JSON and .json.gz (the map
  -- caches are up to about 7 MB), the script review page and its input text, the people's look crops (JPEG).
  ('builds', 'builds', false, 20971520,
   array['application/json', 'application/gzip', 'text/html', 'text/plain', 'image/jpeg']);
