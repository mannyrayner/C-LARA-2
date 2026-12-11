# Community Dictionary resource information

The **Resource information** link shows the resource's creation time, most recent
recorded content update, retained API spend, allocated overhead and combined
recorded estimate. Opening a page or changing accounting settings never advances
the content timestamp and never calls an AI provider.

## Visibility

The additive `0033_dictionary_statistics_public` migration adds one Boolean to
`Dictionary`, with matching Python and database defaults of `False`. Existing
resources and old clients' new inserts therefore remain owner-private. Owners and
active co-owners can share the information with existing viewers. Members then
see it; visitors see it only when the existing public-browsing rules also permit
that dictionary. Sharing statistics does not enable public browsing, discovery or
membership. A hidden, archived or private dictionary does not gain a visitor page.

The separate visibility form updates only this Boolean. A stale form is refused
instead of overwriting a concurrent change. Portable exports retain the setting;
older records without it default to private. New dictionary copies/ports default
to private statistics, as they also start with private browsing settings.

## Accounting inputs

Staff can use **Manage monthly overhead estimates** to enter one month's C-LARA
share of Pro subscription cost in USD, AWS server cost in AUD, and a dated
USD-per-AUD conversion rate and its source. Use gross amounts if tax is part of the
cost to allocate. The original currencies remain visible to staff. These inputs
do not debit credits or change any generation allowance.

Each month is explicit; missing months remain **Not configured**. The pool is
`Pro USD + AWS AUD × USD per AUD`. The resource receives its fraction of new
accepted cards for that calendar month, divided by the corresponding count across
all Community Dictionaries. An entry counts once, at its first accepted nonempty
wording; multiword names/titles are single entries, while distinct entries remain
distinct. Word and sentence entries count; edits, retries and media replacements
do not add cards. Personal custodial collections do not add duplicates. Counts
retain subsequent withdrawals, including moves into a personal collection.

Existing acceptance events supply dates. Legacy/imported content without such an
event falls back to its contribution creation date and is marked approximate.
Accounting months follow the server's configured Django time zone. Current-month
shares are provisional. A month with no accepted cards leaves its entire pool
unallocated. No private dictionary names or system-wide output counts are shown
on another resource's public information page.

API totals use retained preview/capture/port receipts. They include known costs of
failed or discarded attempts and personal-key processing when a receipt exists.
A study and its charge/credit-ledger mirror are not counted twice. Credit top-ups
are not processing costs. Token and speech charges remain estimates; missing
historical receipts or unconfirmed costs are not treated as free. The UI therefore
calls the combined number a recorded estimate, not an invoice total. Exported
content alone does not reconstruct missing historical processing receipts.

### Durable costs and historical reconciliation

New dictionaries receive an accounting coverage marker. Provider workflow saves,
charge observations and draft deletion preserve minimal per-operation monetary
receipts in the existing database audit table. No prompts, words, recordings or
credentials are copied into these receipts. An operation's later cumulative
observations replace its earlier observations; credit mirrors and receipt copies
are never added twice. Unknown provider usage and unfinished requests prevent a
complete total. Expiring or withdrawing a draft does not erase its spending.
This uses the existing schema; no additional migration is required.

Accounting audit events have no entry link and are excluded from ordinary
dictionary exports and contribution histories. Database backups retain them.
Reading resource information never writes receipts or calls a provider. Legacy
receipts still supply supporting subtotals, but an old resource without complete
coverage displays **Cost not available**, rather than presenting its surviving
subtotal as a total. A genuinely new, fully tracked resource may show zero before
any requests. Work performed outside C-LARA needs a separately documented estimate.

Staff with dictionary access can choose **Reconcile historical costs**. An estimate
must state its USD amount, source/limitations and cutoff for request start times.
It replaces costs covered by that period; known later requests are added once.
It does not add the surviving historical subtotal a second time. Choose unavailable
if no defensible estimate exists. Corrections append new records with the actor,
timestamp and previous revision; stale forms are refused. They do not alter credit
balances, provider invoices, generation allowances, content timestamps or access.
Source text is public when the dictionary's resource information is shared, so it
must not contain private account details. Reconstructed amounts remain estimates
and must not be relabelled as verified provider invoices.

Recent active requests block reconciliation. Old interrupted processing states
may remain retained long after a worker's 15-minute recovery window; their draft
retention dates do not establish live provider activity. A reconciliation binds a
fingerprint of its covered receipts. If a late result or changed cost appears in
that period, the estimate's total becomes unavailable until staff review it again.
Identical receipt copies and draft expiry do not invalidate the reconstruction.

The combined figure is withheld if either the API total or required overhead is
unavailable. The overhead figure is explicitly the resource's allocation from the
**full configured monthly pool**, including the current month, rather than a
day-by-day accrual or an additional API bill. Current-month allocation is provisional.

The overhead schedule is stored under the private persistent media root at
`_statistics/overheads.json`, outside source releases and all contribution-media
routes. Writes use a process lock, an expected revision, atomic replacement and
private permissions. Every correction retains previous inputs, actor and time.
A corrupt or unreadable schedule is reported unavailable and is not silently
replaced. Include this private file in operational private-media backups. It is
not included in individual dictionary interchange exports.

## Deployment and verification

Deploy schema expansion separately through the commissioned additive-migration
route, then deploy the UI from the verified schema baseline. This keeps the schema
within the existing restricted policy and permits the previous release to run
against the expanded database. Do not roll back the database or delete content
when reverting a UI release.

Focused tests cover old-client inserts, preservation of existing rows, default and
opt-in access, private visitor denial, stale writes, currency conversion, allocation,
withdrawals, incomplete receipts, deduplication and export compatibility. The
synthetic Chromium exercise checks the information page at a phone viewport and
public opt-in followed by revocation. CI and assistant browser reviews are not
human functional acceptance. Record the exact build and real staging/production
receipts in the private development journal.
