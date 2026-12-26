# Private resumable MAX reference upload

Source APIX at c310c499d9a5717c71b58d4edd941d07503c667f:
artflow/api/web/generations.py lines 121–168 defines a 20 MiB image
and 200 MiB general video cap; source saves public files. MAX must not reuse
that public store. MAX's previous native raw upload stays at 20 MiB.
This slice is deliberately bounded local/CI database storage, not full
source capacity: default 20 MiB; explicit configuration allows audio/video
up to 100 MiB, other kinds stay 20 MiB. No provider-specific limit is raised.

Owner authentication on every route; 2 MiB fixed parts, two-hour absolute
expiry, 3 active sessions per owner, 64 globally and 2 GiB reserved bytes.
Server stores the manifest hash of concatenated lowercase chunk SHA256
values, exact size and private metadata. Init keyed by owner and exact
content/metadata; parts can arrive out of order, identical retries succeed,
different bytes or digest conflict. Re-select the identical file after
connection loss to resume missing parts; different inputs cannot overwrite
previous parts. All session mutation serialized in the DB (including
SQLite), global admission/expiry serialized separately; finalization verifies
every part and manifest, persists the exact bytes with server-measured
duration/digest, atomically removes staged chunks, and returns a single
existing private reference on repeat. No partial public asset, no new
generation or paid request. Expiry sweep removes abandoned bytes; expired
metadata can be reinitialized with exactly the same identity.

Active native MAX client uses this for audio/video >8 MiB, hashes slices
rather than buffering the full file in the browser, preserves owner/session
auth and cancellation; existing raw native paths remain unchanged.
Default cap prevents silent change to actual source/provider limits.
The one-shot expiry sweep is disabled by default (MAX_MEDIA_UPLOAD_SWEEP_ENABLED).
Larger object store, real device/network verification and production review
remain separate; no deployment or live provider action.
