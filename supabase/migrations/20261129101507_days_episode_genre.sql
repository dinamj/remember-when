-- The narrator of the episode people watch. The host may pick another narrator after
-- a build; days.genre is then the next build's, and this column keeps the episode's until that build finishes.
-- Set by the API (jobs.run_job after a finished build, days.patch_day on the first change of a built day) and by
-- `cli.py push` / `move`. NULL: not known yet; the API then falls back to the last finished build's genre.
--
-- Needed because a day built with the CLI has no jobs row and every genre's episode file from comparisons, so without
-- it a new pick played an old comparison episode at once.

alter table public.days add column episode_genre text;

comment on column public.days.episode_genre is 'Genre of the episode to watch (out/episode-<genre>.json); days.genre is the next build''s. Written only by the API and the CLI.';

-- Backfill: the last finished app build's genre, else the day's genre when its episode file is in the builds bucket.
update public.days d
set episode_genre = coalesce(
  (select j.progress ->> 'genre' from public.jobs j
   where j.day_id = d.id and j.status = 'done' order by j.created_at desc limit 1),
  case when exists (select 1 from storage.objects o
                    where o.bucket_id = 'builds' and o.name = d.id || '/out/episode-' || d.genre || '.json')
       then d.genre end);
