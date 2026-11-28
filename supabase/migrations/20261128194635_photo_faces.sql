-- The faces in each photo, found at upload on the full-size original.
--
-- The API detects the faces (YuNet) and turns each into an SFace embedding while the original is still in memory,
-- then stores only the 1024 px copy and these results, never the original. The build matches the embeddings against
-- the selfies. A list of {"box": [x, y, w, h] (0-1 of the upright photo, so it fits the stored copy), "score",
-- "embedding": 128 numbers}; [] when the photo has no face. Null: not looked at (uploaded before this column, or the
-- API had no face models), so the build finds the faces on the stored copy as before.
--
-- Biometric data of everyone in the photo, strangers too. It lives exactly as long as the photo's row: deleting the
-- photo, its person ("on delete cascade" from people) or the day removes it.

alter table public.photos
  add column faces jsonb check (faces is null or jsonb_typeof(faces) = 'array');

comment on column public.photos.faces is 'Faces found at upload on the original: [{box, score, embedding}], [] for none, null when not looked at. Biometric data: goes with the row.';
