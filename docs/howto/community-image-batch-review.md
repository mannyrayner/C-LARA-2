# Review a batch through a pilot

This extends the private entry-picture queue. It does not automatically publish
pictures or generate a source-grounded brief for the editor.

1. Prepare entry IDs and individual instructions in **Batch image generation**.
   Put a representative selection first. Choose a pilot size smaller than the
   whole batch. The remaining entries are held before provider contact.
2. Approve the instructions, style and spending ceiling as usual. The ceiling
   covers the whole batch; the pilot gate does not create additional credit.
3. On progress, compare each pilot candidate with its current main picture and
   full passage/meaning. Save **Keep current**, **Prefer candidate**, **Neither**
   or **Defer**, with an explanation when rejecting the candidate. These choices
   do not select, accept or publish a picture. Existing preview/gallery controls
   still perform those actions separately.
4. Optionally mark a comment as potentially reusable. The page shows these
   comments with their candidate IDs and dates. Choose which actually apply;
   scene-specific corrections should not become universal style instructions.
5. After every pilot candidate has a non-deferred review, explicitly release
   the remaining requests. You may add reviewed guidance and approve sending it
   with their instructions. Only unstarted held prompts are changed. Earlier
   pilot prompts and costs remain intact. The original instruction and added
   guidance are recorded in each changed receipt.

A changed passage or main-picture selection invalidates an open comparison;
reload before reviewing. If it changes after a pilot review, review it again
before release. Resume does not bypass the pilot hold. Unknown provider results
are not automatically retried; a pilot with an unavailable candidate cannot be
released through this screen. Cancel the remaining work and prepare a fresh,
explicitly approved batch if the pilot cannot be reviewed.

Reviews append to the existing private batch receipts and survive preview expiry;
expired media is still removed. Each review records its requester, date, study ID,
main-picture ID, candidate contribution ID when saved, comparison snapshot and
idempotency token. This first version follows the queue's existing requester-only
editor access: it does not grant other collaborators access to someone else's
private previews. Share or publish candidates through the existing authorised
workflows; collaborative review of another requester's queue is future work.

No model call occurs on viewing or saving a review. Loading, saving preferences,
adding guidance and releasing a pilot use normal private-page and CSRF protection.
Releasing only queues previously approved requests, subject to unchanged spending,
permission, settings, concurrency and explicit retry checks.

## Validation and release

Automated tests use synthetic images and mocked providers. Validate the responsive
comparison page and pilot workflow on staging with synthetic data before promotion.
No live-content pilot or production release is implicit in merging this change.
For experiments, preserve the first results and freeze the workflow before a
separate transfer text; do not present familiar or previously attempted works as
unseen to the model.

## Interrupted-worker diagnostics

A caught worker exception now retains a best-effort stage, timestamp and an
allowlisted exception category on the existing private receipt. Returned token
counts are retained separately for investigation if accounting or saving rolled
back. Viewing this information does not retry a request or apply a charge; these
counts do not themselves establish billing or image delivery. Error messages,
tracebacks, credentials and provider bodies are never retained by this diagnostic.

The local Django-Q compatibility layer uses in-memory daemon threads rather than
a durable Django-Q task-results table. A process kill can therefore still leave
an unknown result without a diagnostic. Older interrupted attempts cannot be
reconstructed by this change. Diagnose them from existing operational evidence;
never infer that an absent receipt means the provider did no work.
