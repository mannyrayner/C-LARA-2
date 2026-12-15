# Community dictionary: setup and testing

2 December: [optional reading sequences](community-reading-sequences.md) add
labelled independent stories, Start reading, sentence navigation and editor
ordering controls. Implementation and automated tests are separate from live
acceptance; migration 0031 needs the [explicit schema preparation step](community-reading-sequences-deployment.md).

Latest learner workflow: [Picture, confirm and finish](community-guided-pictures.md), with persistent personal modes and four generation levels (30 October 2026).

30 October: [personal writing practice](community-writing-practice.md) adds private
learner drafts, explained corrections and one approval for subsequent processing.
Active members can enable their own mode in Settings; owner configuration rights
are unchanged.

30 October navigation update: the owner-only [Tools tab](community-tools.md) groups
batch sentences, language versions, expression audio and image-only copies.
Settings retains configuration. Older instructions below that locate these operations
under Settings now refer to Tools; their underlying workflows are unchanged.

New optional workflow: [fully automatic sentences, vocabulary and audio](community-automatic-processing.md), with [installation and trial instructions](community-automatic-processing-install.md). It retains the staged review route and labels automatic publication separately from human review.

Current increment: [credit display correction and read-only audit](community-credit-audit.md); [installation and AWS check](community-credit-audit-install.md). Manny confirms the guidance latency and duplicate-card repairs work on AWS. He now reports unexpectedly large reserved-credit messages. Two misleading labels are corrected; actual holds and refunds need reconciliation with the AWS ledger before changing balances. The focused 82-test suite passes. No migration or collectstatic is needed.


Previous increment: [public browsing without an account](community-public-browsing.md) is
implemented as an owner-controlled, default-off option. The accepted-only visitor
view includes pictures, words, sentences and audio; member permissions remain
unchanged. Migration 0020 is required. Follow the
[original installation runbook](community-public-browsing-install.md) records that increment.
Manny now reports anonymous browsing working on AWS (11 October).

Manny has now reported initial AWS email-reset delivery and successful reset/login.
The earlier apparent failure concerned a different test account sharing his email;
Cathy's independent trial remains pending. Initial laptop/AWS acceptance of the
batch-description, rename and counts update has also been reported. Older
pending-acceptance statements below describe their original increments.

Owners can now [add missing sentences to pictures in a batch](community-batch-descriptions.md), then review
sentences and their derived vocabulary in two stages. This works in the current
dictionary with optional contributor hints, cost approval and incremental runs.
Settings also has an explicit Rename dictionary form; home cards show accepted
sentence and word counts. Migration 0019 is required. Local verification is not
live deployment acceptance.

## Current follow-up — sentence-first vocabulary, 9 October 2026

Manny reports successful AWS conversion of the 150-entry Swedish dictionary, but
independently translated words can disagree with the translated sentence. The
[new two-stage workflow](community-two-stage-porting.md) reviews sentences first, then derives shared
word pages from their final wording with the normal capture/MWE logic. Both stages
support bulk acceptance; vocabulary review shows sentence and picture, and edits
are tracked. Destination Settings can repair an existing version without repeating
sentence translation. Additive migration 0018 and 410 mocked-provider app tests;
local browser checks at phone/desktop widths. Live acceptance of this follow-up is
pending. The 8 October installation and recovery guidance below is historical and
superseded by the new runbook.

## Latest follow-up — sentence language ports, 8 October 2026

Manny reports the image-copy workflow works and a Swedish dictionary with over
150 image-associated sentence entries, roughly 90% accepted without edits. His
French version appeared empty. The old port selected words only; results also
require explicit review/save before appearing in the destination. The
[prepared sentence extension](community-sentence-porting.md) preserves sentence
identity, images, sentence speech and vocabulary links, keeps prior word results
usable, and makes preview-versus-saved status prominent. No new migration.
391 app tests and a mocked Chromium rehearsal support the next trial; live
translation/phone/production acceptance of this follow-up remains pending.
Earlier pending image-copy acceptance below is superseded by Manny's new report.

## Latest follow-up — image-only copy review, 8 October 2026

Manny reports the three description modes work. The next
[prepared repair](community-image-copy-review.md) offers Accepted/Awaiting review/Both copying (default Both),
creates pending copies and lets owners/editors accept a picture by confirming its
description. Next picture includes pending work; original states and custody remain.
376 tests and a mocked browser rehearsal pass; no new migration. Human acceptance
of this follow-up remains pending. Earlier pending AI-mode acceptance is superseded.

## Latest update — three description modes, 8 October 2026

Manny confirms visibility works and requests Cathy's preferred AI-description route.
The prepared [unified workflow](community-ai-descriptions.md) offers Type, Speak and Suggest a description
on equal terms, remembers the choice and reuses the existing review/save/audio flow.
365 app tests and a mocked Chromium desktop/mobile-viewport rehearsal pass. No new
migration; human testing of this increment is next. WordPress/email recovery is
explicitly on hold. Earlier pending visibility acceptance is superseded; its test
environment was not specified.

## Latest follow-up — 8 October 2026

Manny reports the allowance change appeared to work. Cathy's confusion between
the original and newer Swedish dictionaries motivates an owner-only
[Visible/Hidden control](community-dictionary-visibility.md) in Settings. A hidden
dictionary moves into a collapsed section without changing access or contribution
rights. Additive migration 0017; 356 tests and a browser rehearsal pass. Human
acceptance of visibility remains pending; earlier pending allowance status below
is superseded by this report, whose test environment was not specified.

## Current update — 8 October 2026

Manny confirms the audio-recovery follow-up works. The prepared
[picture-description allowance](community-picture-description-limits.md) adds an
owner control under Settings with a daily-cost preview and confirmation. Existing
usage is retained; the default is ten shared attempts per 24 hours. Migration 0016
is additive. 349 app tests and mocked Chromium checks pass; laptop/AWS acceptance
of the setting remains pending. Cathy’s further UX trial is still unreported.

## Current update — 5 October 2026

Manny reports laptop acceptance of the faster review workflow, AWS deployment,
and a German/English port of the 61-entry Swedish/English dictionary. He noticed
one German TTS issue, “curry”, while qualifying his listening ability; this is
not an accuracy benchmark. See the [trial record](../../experiments/community_dictionary/german-port-review-2026-10-05.md)
and [French stakeholder draft](../publications/community_dictionaries_update_fr/README.md).
This supersedes the pending deployment/acceptance statements in older sections below.

## Language versions, 4 October 2026

Manny's first Swedish/English → French/English laptop port mostly works. The
[follow-up](community-language-porting.md) adds contextual category translation,
stronger TTS language instructions and editable uncertain results, including old
blocked previews. Updates can repair earlier generated outputs while protecting
human corrections. 257 app tests, six shared audio unit tests and a real-queue
browser rehearsal pass. Human retesting and AWS porting deployment remain pending.



Latest: Manny reports the first practice update works and requests C-LARA-style
[multiple-choice flashcards](community-practice-choices.md). Multiple choice is now the default
for all six directions, with reveal mode retained. 215 app tests and a browser
rehearsal pass; this follow-up awaits human acceptance. Practice AWS deployment
remains pending.

## Practice and image-generation deployment — 3 October

The [Practise update](community-practice.md) adds six flashcard directions,
picture crosswords and word searches from accepted shared content, with no AI
calls, schema changes or saved exercise copies. 205 app tests and mobile-viewport
browser checks pass; laptop acceptance of practice is the next step.
Manny now reports the preceding image-generation/Settings release installed and
working on AWS, with two photorealistic outputs he liked. See the
[dated evidence](../../experiments/community_dictionary/practice-2026-10-03.md).

## Settings and photos — 3 October

Manny reports successful laptop image-generation use. The [UX follow-up](community-settings-and-photos.md)
puts configuration/style under Settings and adds explicit camera/upload controls
to existing entries, including text-first entries. 189 tests and a controlled
browser rehearsal passed; Manny subsequently reports successful AWS deployment.

## Optional AI pictures — 3 October

The [image-generation first cut](community-image-generation.md) is implemented
and has a broad successful laptop report from Manny. Owners explicitly enable it; editors approve a
shared visual style, generate one picture from a description, preview and save.
Saved pictures retain private storage, review and withdrawal/provenance rules.
Migration 0010 is additive and leaves the feature off. It has not yet been
reported deployed on AWS. Photo-to-illustration
and automatic candidate filtering remain later iterations.

## Current contribution controls — 2 October

The [dictionary-wide participation revision](community-participation.md) replaces
component-level withdrawal and sharing with **Withdraw my content** / **Restore my
content** on each dictionary, plus a withdrawn status and Restore button on the
platform home page. Withdrawal is confirmed; retained content is read-only and
withdrawn members cannot browse or contribute. Owners hand over when withdrawing,
and restoration retains valid prior approval. The one-time migration restores the
laptop's experimental private material as explicitly authorised by Manny.
**156 tests and a Chromium rehearsal pass. Manny reports successful laptop use
and finds the simpler model much better. He now also reports successful AWS
deployment and a withdrawal/restoration trial.** Use the
[deployment sequence](community-participation-aws.md), including database/media
backup and the private-content audit between migrations 0008 and 0009. The guide
now includes the PostgreSQL-client, backup-progress and source-permission corrections
from the [server trial](../../experiments/community_dictionary/participation-aws-2026-10-02.md). Earlier incremental descriptions below
are historical where they describe individual contribution controls.


Status as of 26 September 2026: the implementation and microphone/text repairs
are on `main` and deployed alongside ordinary C-LARA-2 on AWS. Manny reports
successful laptop use on that server and a first physical-phone trial: Cathy
took and saved a picture on her phone, then Manny added a recording. See the
[AWS/phone trial record](../../experiments/community_dictionary/aws-phone-trial-2026-09-25.md)
for the evidence and limits. Phone/browser details and a broader compatibility
matrix remain unrecorded. The Icelandic pilot has been invited but not reported.
`DEBUG = False` is confirmed on the server; remaining deployment warnings about
cookies, redirects and HSTS still need resolution with the nginx configuration.
The next proposed increment adds optional image generation and TTS; it is
specified in the [AI-media and maintenance roadmap](../roadmap/community-dictionary-ai-and-maintenance.md).
Those features and a write-capable operational agent are not installed by the
documentation update. The existing explanation Assistant remains read-only. The later same-day
[situated-learning proposal](../roadmap/community-dictionary-ai-and-maintenance.md#later-26-september-direction-sentences-grounded-in-experience)
adds sentences about pictures, links to earlier entries and personal-history adaptation
to the proposed direction; these are also unimplemented.

- [Specification](../roadmap/community-dictionary.md)
- [App boundary](../../platform_server/community_dictionary/README.md)
- [Existing platform setup](run-django-platform.md)
- [Existing server administration](server-admin-tasks.md)
- [Initial stakeholder report](../publications/community_dictionaries_initial/README.md)

## 28 September addition: learn from a photo

A first implementation now supports one-object photo analysis, confirmation in the
explanation language, target-language wording, optional device-voice preview and
optional dictionary saving. The latest follow-up enables the AI options by default
on the new-dictionary form, with visible opt-outs; existing settings are preserved. See
[photo-learning setup and trial](community-photo-learning.md), including migration,
credits, privacy, daily draft cleanup and the boundary between automated testing
and the pending live phone trial. This is image understanding, not image generation.
The later [entry-photo/audio follow-up](community-entry-photo-audio.md) adds
interpretation from any existing entry image and persistent synthetic audio after
preview/review. Manny now reports that increment is working. The latest
[defaults and named-voice patch](community-voices-and-defaults.md) adds migration
0004. Manny reports it works, then identifies old TTS still playing after a wording
change. The [current-audio repair](community-current-audio.md) addresses that with
67 passing mocked-provider tests, and Manny confirms the fix on his laptop.
Manny reports successful completion of the AWS update on 29 September.
A device-by-device acceptance record for the AI additions remains open. Sentence learning and dictionary lookup
remain deferred while operational autonomy and small user-requested improvements
take priority.

## 30 September: clearer saving and invitations

Cathy reports difficulty finding Save and losing an unsaved image. The
[save and invitation update](community-saving-and-invitations.md) adds top/bottom
Save controls with explicit one-click permission, clearer draft status and
leave-page protection, plus owner-only account selection for invitations.
Manny subsequently accepted the password recovery and recording/logout changes
on the laptop; the combined changes are on main at `b945623`. See the
[recording/logout runbook](community-recording-and-logout.md) for that iteration.

## 1 October: pictures and words

Manny reports successful joint use with about fifty Swedish entries. The next
[manual picture/word linking increment](community-picture-word-links.md) adds
Pictures/Words browsing, links to existing words, inline listening and hidden
translations, and word pages with their associated pictures. Its 95 app tests
and controlled browser rehearsal pass. Manny now confirms that the sofa/cat
workflow works first time on his laptop. He subsequently reports successful AWS
installation and exploratory use. The latest main commit is `ffbbef9`; this does
not add a new physical-phone/device-matrix report.

## 1 October: provenance, collections and membership

The [contribution-control revision](community-contribution-control.md) implements
separate word/translation/category provenance, personal collections, withdrawal
and explicit resharing, persistent inactive memberships and optional two-person
membership decisions. Migrations 0006 and 0007 are required. 118 app tests and a
disposable Chromium phone/desktop rehearsal pass. This increment awaits Manny's
laptop acceptance and AWS deployment; prior server success concerns picture/word
links. Follow the new runbook's backup and migration instructions.

Manny subsequently reports successful installation/restart/new-entry creation,
with a contribution-list usability issue. The
[entry-context follow-up](community-contributions-by-entry.md) groups My contributions
by entry with own-component controls and grey reference context; 128 app tests
and a disposable browser rehearsal pass. This follow-up adds no migration.
Manny now confirms laptop testing of My contributions works as intended and
requests check-in. AWS/physical-phone validation of this increment is still pending.

The [2 October immediate-restoration follow-up](community-immediate-restore.md)
responds to Manny's report that the Share back shortcut is an improvement but still
too complicated. Returning to the original entry now takes one click; unchanged,
previously accepted material keeps its approval. New/unreviewed or moderated material
still needs review. 148 app tests and a controlled browser rehearsal pass; human
acceptance and new AWS/physical-phone validation are pending. No migration is added.

## Current installation

Use the current `main` branch and the normal server deployment procedure below.
Do not reapply the historical prototype or repair patches to `main`; their
changes are included in implementation commit `692e44d`. Private media storage,
database migrations and `collectstatic` remain part of initial server setup.
As of `a7e8870`, the shared settings hardcode `DEBUG = False`, including on a
laptop. A local development configuration must explicitly enable debug mode
to use Django's normal development static/public-media serving; production
nginx already serves those public paths. Environment-specific settings are a
pending configuration improvement, not an implemented environment switch.

## Historical instructions: update an installed prototype 1

These instructions describe the earlier patch installation before merge to `main`.

Save `community_dictionary_repair_02.patch` one directory above the checkout.
Preserve unrelated local edits, then run from the repository root:

```bash
git switch feature/community-dictionary-prototype
git apply --check ../community_dictionary_repair_02.patch
git apply ../community_dictionary_repair_02.patch
cd platform_server
python manage.py test community_dictionary
python manage.py runserver
```

Apply only if the check succeeds. This patch is based on the delivered prototype
1 file contents; a different commit message or SHA does not matter. It needs no
new dependency or database migration. Restart the local server and hard-refresh
(**Ctrl+F5** on Windows). On the deployed server, also run the existing
`collectstatic` and service-restart steps so the new recorder script is served.

Choose **Check microphone**, grant access and speak. The input level should move.
If it stays still, stop the check, select the input used successfully in Audacity,
and check again. Device names may appear only after permission is granted.
Record, stop and listen before sharing. Detected silent takes are not saved and
do not replace an earlier recording. If this still fails, report the browser
version, selected input, level-meter behavior and displayed message.

For existing entries, **Add words** or **Edit words** opens the visible word,
translation/meaning and category fields. For example, enter `katt` and `cat`,
then **Save words**. Either can be searched in Browse; category filtering is
also available. Members' proposed changes still need editor acceptance. For new
entries, all three fields are visible below the picture/voice controls and remain
optional. Existing pictures and recordings are retained.

After reviewing the repair, commit from the repository root:

```bash
git add platform_server/community_dictionary experiments/community_dictionary \
  docs/howto/community-dictionary.md docs/global_workspace
git diff --cached --check
git diff --cached --stat
git commit -m "Improve community dictionary recording and word discovery"
git push
```

## Historical instructions: apply the functional patch

These instructions describe the original bootstrap-to-prototype installation.

Save `community_dictionary_prototype_01.patch` one directory above the checkout.
With unrelated work preserved and the working tree clean, run from the repo root:

```bash
git switch feature/community-dictionary-prototype
git rev-parse HEAD
git apply --check ../community_dictionary_prototype_01.patch
git apply ../community_dictionary_prototype_01.patch
```

The recorded HEAD is `bc21188595bae9f2ee89c080243a76fdd4a960b1`. Run the
application command only if the check succeeds. Inspect conflicts if your
branch has moved; do not force application.

Activate the existing development environment, or create one:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
cd platform_server
python manage.py check
python manage.py makemigrations --check --dry-run community_dictionary
python manage.py test community_dictionary
python manage.py migrate
python manage.py runserver
```

The migration is included; do not generate a replacement. The new dependency
is Pillow, used to validate, resize and strip metadata from pictures. Use a
local development database for tests, with no production database environment
variables set. The tests use temporary private media and require no AI keys.

Open `http://127.0.0.1:8000/community-dictionaries/` and log in with an existing
C-LARA account. For a fresh local database, `python manage.py createsuperuser`
creates an initial login. Additional test accounts can be created through the
existing administration interface. The app sends no invitation emails.

After reviewing the patch and checks, stage its changes and commit from the
repository root:

```bash
git add .gitignore .github/workflows/ci.yml requirements.txt \
  platform_server/platform_server/settings.py platform_server/platform_server/urls.py \
  platform_server/community_dictionary docs/README.md \
  docs/roadmap/community-dictionary.md docs/howto/community-dictionary.md \
  experiments/community_dictionary docs/global_workspace
git diff --cached --check
git diff --cached --stat
git commit -m "Implement community dictionary construction prototype"
git push
```

## First use

1. Create a dictionary, for example “Svenska tillsammans”, with Swedish as its
   language. The owner can contribute and accept their own material immediately.
2. Under **People**, invite an existing account by username. The invited person
   opens **Community dictionaries** and accepts. Membership does not send an email.
3. Create a named partnership with another joined dictionary member. They accept
   that separate invitation under **People**.
4. Choose **Contribute**, take/choose a picture or record audio, listen, confirm
   permission to share and submit. Written information is optional.
5. On the entry, choose **Ask partners**, select the partnership and request audio
   or a picture. An explanation may be written or spoken.
6. The partner opens **For our group**, responds on the same entry, and discusses
   it. An editor accepts the response; the request becomes complete. Try the
   reverse direction as well.

**Awaiting review** shows pending contributions; **Accepted** is the default
browse view. Contributions and versions preserve attribution. **Edit words**
proposes a complete wording revision; older accepted wording remains until
review. A stale proposal produces a conflict message. An editor can restore an
accepted wording version or choose another accepted main picture. Owners and active co-owners manage roles under **People** and dictionary settings under **Settings**. Active owners and co-owners can appoint further co-owners without a fixed limit; only the original owner removes co-owners. Dictionary access remains private.

## Deploy through the existing server

Use the normal server runbook and preserve its existing environment/security
configuration. Before deploying, back up the database and existing platform media.
Deploy from `main`, which now includes the dictionary implementation and repairs.

For the documented `/srv/C-LARA-2` installation, create private storage owned
by the application service account (the existing runbook uses `ubuntu:www-data`):

```bash
sudo install -d -m 2770 -o ubuntu -g www-data /srv/C-LARA-2/platform_server/private_uploads/community_dictionary
```

The default location is that directory. Alternatively set
`CLARA_COMMUNITY_MEDIA_ROOT` in `/etc/clara2.env` to another private, writable
absolute path. Do not put it under public `media` or `staticfiles`, or create an
nginx alias for it. Django checks the configured public roots; an operator must
also check any other nginx aliases. Media is served through authenticated views.

After pulling the reviewed `main` commit, activate the environment and run:

```bash
cd /srv/C-LARA-2
. .venv/bin/activate
python -m pip install -r requirements.txt
cd platform_server
set -a
. /etc/clara2.env
set +a
python manage.py check
python manage.py migrate
python manage.py collectstatic --noinput
sudo systemctl restart gunicorn-clara2
```

The app uses no task worker. Follow the existing runbook if other changes in the
deployed commit require worker restarts. Verify ordinary C-LARA login/project
access as well as `/community-dictionaries/`.

Use HTTPS for phone recording. In the existing nginx server block, permit a
request body large enough for a picture plus a recording, for example
`client_max_body_size 32m;`. Each individual file is limited to 15 MiB by the app.
Run `sudo nginx -t` before reloading nginx if its configuration changes. Keep
normal production TLS, session and debug settings from the existing deployment;
this feature patch does not replace the platform's deployment configuration.

## Drafts, recovery and removal

Text, selected photos and completed recordings are saved in IndexedDB where the
browser permits it. The page says whether a draft is local, sharing is in progress,
or the server has confirmed receipt. A retry carries the same submission ID;
the database commits the receipt and contributions together. Reusing an ID with
changed content gives a conflict, rather than overwriting an earlier submission.

Reloading the same form under the same account restores its draft. Keep the
page open if local storage is unavailable. An active recording is not saved
until it stops. Browser data clearing, eviction, private browsing policies and
a device change can lose local drafts. This is not an offline app: opening pages,
retrieving others' work and submitting need a connection. Drafts persist on that
browser after logout, so avoid shared browser profiles for sensitive material;
**Discard local draft** removes the saved draft for that form.

Editors can remove contributions or entire entries, with a confirmation. Media
files are deleted after the database transaction commits; removed contributions
retain a minimal attribution/status record, with their content cleared. Server
backups and existing owner exports may still contain earlier copies. Changing
membership removes future server access but cannot recall files already downloaded.

## Simple dictionary presentation

Owners and active co-owners can choose **Presentation** in Settings or when creating a dictionary. **Full dictionary** remains the default for existing dictionaries, older backups and new forms. **Simple dictionary** presents accepted word/expression entries as one searchable, category-filtered collection. Names and titles remain complete entries; identical wording does not merge separate records.

The collection and detail page use the same current shared word picture, falling back to a usable accepted entry picture. Missing pictures or recordings do not hide a word. Listen uses current accepted audio, including human recordings; browsing never starts generation. Picture attribution, AI labels and contribution history remain accessible. Changing the picture through the existing word-picture controls changes this shared selection. Quiz clue suitability remains independent of presentation.

Simple contributions use the existing word-entry form and review permissions. Sentence browsing, reading sequences, picture-description prompts and personal sentence workflows are omitted from ordinary Simple navigation. The saved Full-mode workflow preference and all sentences, media, histories and IDs remain intact. Switching back to Full restores those views. Existing entry and word bookmarks retain their access rules. Presentation does not change privacy, discoverability or membership.

The mode is included in dictionary exports, image copies and new language versions. Older serialised backups without it use Full. The additive migration0032 stores the mode on Dictionary, with both an application default and a persistent database default of `full` so that previous application code can still create dictionaries during schema-first preparation or code recovery. This does not add a new database file. Deployment requires the separate migration-capable route; the ordinary code-only controller continues to reject migration changes.

## Export, backup and restoration

An owner or active co-owner’s **Download this dictionary and its media** link downloads a ZIP containing:

- `manifest.json`: format/version, dictionary ID, original contributor IDs and usernames;
- `records.json`: Django records for the dictionary, members, partnerships, entries,
  individual contributions, requests and activity events;
- `media/`: files matching contribution `file_path` values;
- `README.txt`: package interpretation.

It excludes passwords, email addresses and submission receipts. It is an interchange
export, not a one-click import or a complete server backup. Retain usernames/IDs
when moving data; a new installation needs explicit user and record-ID mapping.

For operational recovery, back up **both the complete platform database and the
private media directory**, alongside the existing public media backup. Include
auth accounts and submission receipts. Stop writers during the snapshot so the
database and media refer to the same point in time. Use the installed database's
normal backup tool: SQLite's backup API for SQLite, `pg_dump`/`pg_restore` for
PostgreSQL. Preserve service permissions and the deployed commit/dependencies.

For a local SQLite restoration rehearsal, stop the development server, copy
`platform_server/db.sqlite3` and the configured private media directory into a
dated backup directory, then restore those copies into a separate test checkout
with the same commit and media setting. Never rehearse by overwriting production.
Run `manage.py check`, log in as both contributors, play media, inspect the group
queue and review history, and retry a recorded submission. The automated fixture
restore test checks IDs, attribution, requests and media bytes; it does not replace
this full operational rehearsal on the actual server/database.

## Phone trial and feedback packet

Record the installed commit, phone model, OS and browser version. Run on one
actual iPhone/Safari and one Android/Chrome device; they have not been selected
or tested in this development environment.

- Take a photograph and record without entering a target-language word. Listen,
  rerecord, submit, reload and check the saved result.
- Have the other account request/respond/discuss/review in both directions.
  Play each phone's recording on the other phone. Add a third partner if available.
- Deny microphone permission, recover, and try choosing an existing audio file.
  Try camera capture and gallery selection. If a HEIC image cannot be decoded,
  choose/export a JPEG; supported server image formats are JPEG/PNG/WebP/GIF.
- Make a draft, reload and recover it. Temporarily disconnect during an upload,
  reconnect and retry; verify there is one contribution. Also check the honest
  warning when local draft storage is unavailable.
- Propose conflicting wording changes; review one, check the conflict on the
  other, restore an older version, and remove test media.
- Verify a non-member cannot open copied entry/media links. Export the test
  dictionary and rehearse a backup restoration in a separate environment.
- After a short introduction, try the central tasks without live coaching.
  Record confusing steps, editor effort, enjoyment and whether you want to continue.

Browser recording selects a supported MP4/WebM/Ogg format; uploaded WAV/MP3 are
also supported. This prototype does not transcode audio, so cross-device playback
is a specific acceptance check. Long recordings, background recording, full offline
use, public dictionaries, AI media generation and practice are outside this build.

Send one consolidated report with successes, failures, reproduction steps and
screenshots/log excerpts without credentials or private community media. That
report initiates the next repair iteration.

## Pronunciation follow-up (5 October 2026)

The prepared [homograph guidance and bounded silence retry](community-tts-guidance.md) increment
includes review warnings, explicit cost accounting and additive migration 0013.
275 app tests pass. Manny now reports successful chat/lit generation and a successful
small-dictionary laptop test. The local startup notes now retain `--insecure` for
static files with `DEBUG=False`. Manny subsequently reports AWS conversion/review
of 61 French entries, with four initially unsatisfactory recordings; two remain
unresolved after his local remedies. A review-UX follow-up adds next-item navigation,
saved-word labels and private attention flags (migration 0014; 286 passing tests),
still awaiting human acceptance.

See [review workflow and installation notes](community-port-review.md).

## Optional picture descriptions

The owner can enable **Picture descriptions (OpenAI)** under Settings. Members then
use **Describe a picture**, or **Describe this picture** inside an existing accepted
image, to turn their intended spoken/typed meaning into a bilingual sentence and
linked words/audio. Meaning confirmation publishes immediately; language checking
is a separate editor action. A shared **Needs attention** tab collects member reports.
See [the first-cut workflow and limits](community-picture-descriptions.md). This
option starts off and awaits laptop/physical-phone acceptance; human contributions
remain available without it.


7 October follow-up: [picture-description expressions, editable vocabulary and image-only test copies](community-picture-descriptions.md). Manny reports a faster laptop workflow; the correction patch has 324 passing tests and now has reported small-Swedish-dictionary laptop acceptance. AWS deployment and larger trials are next; further MWE refinement is deferred until after that trial.

## Email password recovery

The optional [email recovery workflow](email-password-reset.md) adds Forgotten password?
to both login pages after SMTP configuration. See its [installation runbook](email-password-reset-install.md).
Optional [anonymous browsing](community-public-browsing.md) is implemented separately;
it is off by default and does not relax the member endpoints' permissions.

## Forms used in sentences

Sentence vocabulary can now show the actual form, its contextual translation and
audio alongside the dictionary lemma. Owners can use **Tools → Add missing sentence
forms** for existing material. See [sentence forms](community-sentence-forms.md)
for cost approval, corrections, retries and the first-version limits.

See [Co-owners](community-coowners.md) for shared management and dictionary downloads.

## Private copies of accepted reading material

Owners and active co-owners can use **Tools → Create a private copy** to take an
editable snapshot of accepted content. The copy starts private, undiscoverable,
and accessible only to its creator. Invite its own members afterwards; source
memberships, discussions, drafts, practice attempts, processing jobs, spending
permissions and receipts are not copied. New image generation and automatic word
pictures start off.

The copy retains accepted words/sentences, translations/categories, media,
selected pictures, vocabulary links, contextual forms and their recordings,
word-picture selections and reading sequences. Existing media files are reused;
cloning sends no AI requests. Local references are remapped to the new dictionary.
Edits affect the copy, while original attribution and custody remain intact:
withdrawing original content also withdraws its copies. A missing accepted media
file stops the operation without creating a partial dictionary. Replaying the
same submitted form returns the original copy instead of creating another one.
