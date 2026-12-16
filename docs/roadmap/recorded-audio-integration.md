# Recorded narration: native alignment, review and import

Status: partial implementation. The shared aligner, Audacity label import and
reviewed-recording pipeline/HTML compilation are implemented and tested locally.
Source decoding and reviewed clip extraction are also implemented in the shared
service. Native project upload/timing review and background extraction are
connected. Explicit ready-import selection now reaches normal project
compilation; deployment and remaining presentation/import paths are outstanding.

## Intended behaviour

An editor supplies a source recording and authoritative, explicitly grouped text.
The application presents proposed intervals beside that text, with candidate and
context playback, recognition alternatives, editable boundaries and separate word
match / join judgements. Approved clips can become narration in a dictionary or
a C-LARA-2 project. A recording always follows its original wording; a parallel
modern reading is a separate support layer.

## Existing evidence and integration points

`scripts/align_recorded_audio.py` implements review-only semiglobal alignment,
including character matching for contractions and word divisions. Complete edge
words are required for strict boundary proposals; an approximate matched span is
separately exposed when an edge is incomplete. Tests cover introduction handling,
missing edges, repeated readings, joined words and timestamp problems. A supplied
recording can produce different results with different recognizers; model size
alone does not establish which proposed transcription is preferable.

C-LARA-2 `Project.audio_mode` now supports `tts`, `none` and `recorded`, with an
explicit selected-import relationship validated by the normal compile worker.
Community Dictionaries already accepts uploaded recordings as contributions and
can clone accepted text, media, vocabulary and reading sequences into a private
copy. Reuse these ownership and dependency mechanisms.

The pipeline now accepts `audio_mode="recorded"`, a `recorded_audio_manifest`
and a `recorded_audio_root`. It revalidates both segment wording and clip hashes
even on compile-only runs, copies the clips through the existing HTML media
resolver and renders reader/source credits. Project settings expose this mode; a ready reviewed import must be selected
explicitly. Native extraction validates source and clip media before making manifests.

`pipeline.recorded_audio.timings_from_labels` accepts Audacity interval labels
whose labels match segment IDs. It also supports point labels followed by an
explicit final `__end__` marker. This route requires no ASR. Imported times remain
review proposals; manual labels alone do not prove that the audio matches the
words. The existing recognition-based aligner is now in
`pipeline.audio_alignment`, with the original CLI retained as a wrapper.

`pipeline.recorded_audio_media.extract_reviewed_recording` validates a local
audio-only source against its reviewed SHA-256, decodes it, checks all approved
intervals against the measured duration, and creates a new private source/clip
directory. The service forces the expected input format, restricts protocols,
retains source bytes, verifies extracted WAV durations, and writes the manifest
only after every clip passes validation. Existing destinations are never
overwritten; failed new imports are removed. Calling web views still need
permission checks, upload limits, private media serving and durable request
idempotency. No recognition is performed by this extraction path.

## Native project review

Project annotators and owners can upload a private original, retain reader/source
credits and permission confirmation, and review the current grouped text. The
page has editable times, passage/context playback and separate word-match/join
judgements. Revision checks prevent simultaneous overwrite, changed text blocks
old reviews, and each save retains the prior review rows and editor identity.
Originals are stored outside public media and served only through an authenticated
project-editor view. Uploads are bounded and format-restricted, but decoding and
duration validation remain the extraction service's responsibility. An upload or
saved review does not install narration or publish content.

Approved review revisions now queue durable background extraction with one import
identity per revision and a single worker claim. Repeated submissions/deliveries
reuse the existing job; uncertain queue outcomes are retained for inspection,
not automatically retried. Workers check editor authority, current text and the
frozen review revision before and after extraction. Ready imports retain their
manifest/source; failed or running imports are never selected implicitly.
Workers also retain timestamped phases and per-passage completion counts. The
review page polls progress without discarding unsaved edits, and ready results
show a table of source text, intervals and protected extracted-clip players after
reloading. Changed clip bytes, invalid indices and unauthorized access are
rejected by the media view. Saved recognition proposals and alternatives are connected below; the three-column
reading layer is connected below.

Project owners can explicitly select a current ready import for future narration.
The normal compile worker resolves its manifest/media directory, validates current
text and clip bytes, and uses the existing recorded pipeline/compiler path.
Audio/compile-only runs in this mode need neither an AI client nor minimum API
credit. Existing TTS/no-audio modes retain their normal behaviour. Missing, stale
or cross-project selections fail visibly, with no fallback to TTS. Selection
does not publish; source/review/import history remains retained.

Pending: raw timestamped-transcript adapters, existing-image import and CD integration. No ASR service is called
by the native page; saved proposal packages and Audacity labels can be imported below.

## Indigenous-language route

Known text and manual/label-track timing must remain usable when recognition is
unavailable or poor. A future acoustic forced-alignment adapter can propose finer
timings, but it needs language-specific evaluation; knowing the transcript does
not establish that a mismatched acoustic model can locate it reliably. Preserve
manual anchors, editable boundaries, repetitions, omitted passages and reader
credits. Measure correction effort as well as cut accuracy. The existing legacy
course method is a useful baseline:
https://aclanthology.org/2023.computel-1.3/ .

## Ordered implementation

1. Put the alignment engine behind a reusable pipeline interface, retaining the
   existing CLI as a wrapper and its current tests. Preserve original source
   text and recognizer output; expose discrepancies rather than rewriting either.
2. Add a native editor review/import workflow. Store the source recording,
   reader/source credits, ordered text snapshot, recognizer identity, timestamps
   and review state. Support already timestamped recognition as an import input;
   recognition adapters must run outside a blocking web request. Existing results
   remain usable without buying a new recognition pass. Show both default and
   alternative cuts when supplied. Let reviewers adjust timing while retaining
   the previous proposal and context playback.
3. Add an explicit recorded-narration mode to C-LARA-2, with validated segment
   identity/text hashes, imported clips and compiler support. Recompilation must
   reuse imported recordings and must not silently replace them with TTS or
   assign the original narration to a modern paraphrase. Missing/stale recordings
   must be visible and repairable.
4. Add original / light-edit / modern-reading support to the C-LARA-2 reading
   presentation. Preserve verse numbering and user-supplied grouping, including
   a final singleton. Keep grammar notes and interpretation distinguishable.
   Attach existing relevant images through ordinary project media support.
5. Exercise Community Dictionaries import on a cloned short work. Preserve the
   original dictionary and use the clone's local entries and reading sequence;
   reader credits and recording provenance travel with each imported clip.
   Existing word audio and vocabulary should remain available. Publication and
   discoverability are explicit actions after visitor checks.

## Release and acceptance

Use the existing feature branch and deployment controller: targeted local tests,
CI, staging feature checks, then production promotion of the verified build.
Deployment permission is distinct from evidence that installation succeeded.

Required checks include unauthorized access and private-media protection,
validation of finite monotone intervals and recording duration, source-text
changes between review and import, repeat submission without duplicate imports,
uncertain edge words remaining visible, current source ownership, exact playback
mapping, retained old recordings, and end-to-end recorded narration after a fresh
compile. Include a no-new-recognition import path. The original-resource / clone
comparison must remain meaningful.

The initial content targets are one short English poem and one complete Italian
canto. A complete three-column canto review can be imported without expanding it
into vocabulary cards. A whole-Commedia rollout, new large generation budget or
publication of private study material is outside this initial integration.

## Remaining work

Raw timestamped-transcript adapters,
existing-image import, Community Dictionaries attachment, browser acceptance,
merge and deployment remain outstanding. The shared pipeline, compiler and
source-extraction foundations are implemented; they are not a deployed native
workflow. The offline prototype and a review document do not establish
that any of these have shipped.

## Native label import

Editors can paste Audacity interval labels or point labels with a final
`__end__` marker on the recording review page. Labels use the displayed
`page.segment` identities and must cover every passage in text order.
Import retains prior review history, resets words/join approvals and never
selects narration or publishes. A stale text/revision or invalid timing leaves
saved rows unchanged. The supplied recording duration bounds proposals;
extraction independently verifies the actual source and duration.

The 50-test Django review/import/selection suite passes, including label identity,
point-marker, malformed/overlapping/nonfinite timing, stale-edit and viewer-access
checks. No recognition call is made by this path. Browser and release acceptance
remain pending.

## Saved recognition proposals

The review page accepts a JSON package of precomputed alternatives. It does not
run recognition or alignment in the web request. Schema 1 has `source_sha256`,
positive `duration` and ordered `segments`. Each segment supplies current `page`,
`segment`, authoritative `text` and up to six `proposals` (an empty list means no
match). Each proposal has `recognizer`, finite `start`/`end`, raw recognized
`heard` words, string-list `issues` and boolean `boundary_complete`.

The source digest, passage identities and text must match before any rows change.
Import stores alternatives while clearing current times and judgements. Candidate
and context players use the proposed interval; choosing it fills editable times
and clears approvals, but requires saving and listening review. The printed text
never comes from recognized words. Every alternative retains its warnings;
reported complete anchors do not certify word accuracy or the cut.

Validation: 59 Django review/import/selection tests and the JavaScript playback/
selection unit test pass. These do not establish browser or listening acceptance.
Raw recognizer timestamp adapters, automatic recognition queueing and release
remain separate unfinished work.

## Parallel study readings

Project editors can import a source-bound JSON schema-1 package through the native
annotation page. Ordered segments identify `page`, `segment`, `original`, `light`,
`modern` and optional `notes`/`verse_start`/`verse_end`. All nonempty source
passages must match. Saves use a project-version guard, retain prior packages in
private history, and do not compile or publish. Cloning copies the current layers;
project snapshots retain both current layers and history.

Normal compilation validates the original again, presents original/light/modern
columns (stacked on narrow screens), highlights light edits/omissions, and shows
study notes separately. Only the original has annotation and narration controls.
The pipeline preserves original token/audio data; clearing project layers removes
stale presentation data from a prior intermediate artifact. Translation and study
notes remain distinct. These are draft study aids, not expert-certified editions.

Validation: 67 Django tests covering parallel imports, snapshots and recorded
selection pass, plus three pipeline tests. The normal recorded compile worker
retains layers while making no AI/TTS call. Migration dry-run and diff checks
pass. Browser/listening acceptance and deployment remain pending.

## Ordinary poetry line breaks

The ordinary reader now uses the same explicit-newline preservation as parallel
readings. A tercet retains its three source verse lines; narrow screens may wrap
a long line. This does not change page boundaries, segment identities, annotation
or audio units. A fourth pipeline test covers the ordinary-reader case.
Several-tercet desktop pagination and importing existing scene images remain
separate unfinished work. This branch change is not deployed yet.

## Manual sentence-translation propagation

A native Purgatorio XVI edit exposed that the page-oriented editor saved the
translation stage but initialized later stages from segmentation without copying
the sentence translations. Audio/HTML therefore lost them. Copying each saved
translation into the MWE-stage segment now carries it through lemma, gloss and
pinyin. The existing save test now checks all five stages and uses a valid
non-MWE fixture. This correction still requires staged release. Longfellow's
49 verified passage translations are preserved in private project579 snapshots;
the original TTS baseline was restored until this defect is deployed.

## Responsive reading and optional translation comparison (design)

Keep passage identities and narration boundaries independent of presentation.
A desktop continuous view can show several tercets while a narrow screen shows
fewer. Preserve each tercet's explicit verse lines and existing audio controls.
No source regrouping or audio regeneration is implied by this layout change.

A future reader choice should distinguish the attributed Longfellow translation
from a separately reviewed modern-English AI draft. Changing English support
must leave Dante's original, word annotations and narration unchanged. Reading
preference alone cannot establish comprehension or learning benefit.

Research logging is a separate, unimplemented proposal. The resource should work
fully when a visitor declines. Before collection, specify a voluntary opt-in,
plain-language purpose, exact events, retention, access and withdrawal limits,
and settle the applicable ethics-review route. Collect no pre-consent research
events; a later opt-in must not backfill prior browsing. Avoid names, account IDs,
IP addresses and free text in the research dataset. A random session identifier
can still link events and should not be described as guaranteed anonymous;
publish only appropriately aggregated results and explain re-identification risk.
Stopping consent stops further collection. Explain when already aggregated data
can no longer be removed. Translation selection and research consent remain
independent. No research collector is implemented or enabled by this design note.

## Manual-editor release checks

Restore persistent page-editor and stage-editor navigation for editors regardless
of the dialogue assistant's current suggestion; viewers do not get these controls.
The phase-1 salvage fixture now splits between complete source words and asserts
successful save, both resulting segments, retention on the unchanged page and
invalidation of downstream data. Its old concatenated fixture inserted spaces
inside a source word and was correctly rejected by the text-preservation guard.

## Existing illustration import

The annotation page now links to an editor-only upload form for an existing
JPEG/PNG, target page, source/credit and reuse-permission confirmation. It stores
an immutable image variant in the existing project image workflow. Selecting it
as the main page illustration is explicit; older versions remain. Without that
selection, the existing main image stays selected. Import does not generate,
compile or publish, and changes no text, readings or audio.

The form checks project revision and current grouped-text identity under the
project lock. Invalid pages, stale text, unsupported/corrupt files, images over
10 MB or 20 megapixels, viewer/outsider access and missing permission are rejected.
A failed database write removes only the new uploaded file. Credit and permission
confirmation remain in the retained version's descriptive metadata. This uses
existing image models; no schema migration is introduced. Staging/browser
verification and installation of the recovered canto illustrations remain open.

## Reviewed clips as dictionary drafts

A ready import links to a two-step native attachment page. An editor chooses the
dictionary entry and clip, previews the destination and clip, then confirms reuse
permission. Both project and dictionary editing rights are required. Current
review, grouped source, clip hashes, target wording/revision and language must
match. Layout whitespace is ignored; words, case and punctuation remain bound.

The copy uses existing private dictionary storage and audio contributions. It
retains reader/source credits, source/clip hashes and import identity. Repeated
submission for the same import, clip and wording reuses the prior pending or
accepted contribution. Old audio and source clips remain; no text, project
narration, publication setting or word audio changes. A failed database write
cleans only newly copied files. This introduces no schema migration or paid call.

Acceptance remains the dictionary's separate action. A pending reviewed-recording
contribution cannot be accepted after the entry wording changes. This is not
permission to attach arbitrary private recordings to another user's resource.
Native staging/browser checks and the actual content clones remain unfinished.
