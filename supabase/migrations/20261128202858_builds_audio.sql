-- The narrator's voice (Gradium): the build stores one Ogg Opus clip per spoken line
-- in <day>/out/voice/<key>.ogg, next to its .json. The builds bucket takes audio/ogg too from now on.
update storage.buckets
set allowed_mime_types = array['application/json', 'application/gzip', 'text/html', 'text/plain', 'image/jpeg', 'audio/ogg']
where id = 'builds';
