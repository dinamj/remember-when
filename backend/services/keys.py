"""Cache keys: every paid result in <day>/out/ is filed under a hash of its actual input, so a cached result can only be
reused for the same input. Photo ids (p01, p02 ...) and place ids (place1 ...) follow time order and shift when photos
are added, so they are never part of a key.
"""
import hashlib
import json
import pathlib


def file_key(path):
    """A photo's (or selfie's) identity: sha1 of its bytes, first 16 hex digits."""
    return hashlib.sha1(pathlib.Path(path).read_bytes()).hexdigest()[:16]


def key_of(obj):
    """Hash of any JSON-able input (sorted keys, so dict order doesn't matter), first 16 hex digits."""
    return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
