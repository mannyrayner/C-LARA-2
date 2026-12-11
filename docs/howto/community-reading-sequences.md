# Reading sequences in Community Dictionaries

A reading sequence gives sentence pages a continuous reading order. A dictionary
can contain several independent sequences, such as one per novel. Categories,
word pages and ordinary dictionary browsing remain independent of that order.

## Reading

The dictionary's **Start reading** button opens the first sentence directly when
there is one sequence. With several sequences it offers a chooser. Each option
uses the sequence's optional label, or its first available sentence if the label
is empty. Sentences outside a sequence are not offered as starting points.

Each sentence in a sequence shows its label, if supplied, its position, and four
controls at both the top and bottom of the page:

**Go to start · Previous · Next · Go to end**

On a passage page, press **Left Arrow** for **Previous** or **Right Arrow** for
**Next**. The new page opens at the passage, with its **Listen** control in view
when a recording is available. Text fields, the **Go to page** field and audio
controls keep their usual arrow-key behavior.

Unavailable controls remain visible and disabled at either end. Navigation stays
within the current sequence and uses the same accepted-content visibility rules
as public sentence browsing. Archived sentences, withdrawn text and drafts are
not exposed by navigation. Temporarily unavailable sentences are skipped; their
saved places remain available if the text becomes readable again. The position
counts only currently readable sentences.

At least two readable sentences are needed for a sequence to appear to readers.
A singleton does not create reading controls, and **Start reading** is absent
when no qualifying sequence exists. Search, category and word-view filters do
not change a story's reading order or its available starting points.

## Creating and editing

Owners, co-owners and editors can open **Reading sequences** from the dictionary
options. Owners can also find it on **Tools**.

1. Choose **New reading sequence** and optionally supply a label, for example
   *Inferno — Canti I–X* or a Jules Verne novel title.
2. Select the accepted sentences belonging to that story. Search by sentence
   text or category; **Select shown sentences** helps select a whole category.
3. Use **Move up** and **Move down** to arrange the selected sentences, then
   save. The displayed numbers show the submitted reading order.

On a sentence page, **Reading order** places it before or after another sentence,
or removes it from reading order. Placing two unassigned sentences together
creates an unlabelled sequence. Moving between stories reconnects the old
neighbours and inserts the sentence into the destination story. Labels belong
to sequences and stay with their stories when an opening sentence moves.

In this version a sentence belongs to at most one sequence. Use its **Reading
order** page to transfer it from another sequence. The overview supports bulk
ordering of a story but does not prescribe an order between stories. Without
JavaScript the forms and per-sentence placement still work; the bulk move and
filter controls are progressive enhancements.

If another editor saves reading order while a form is open, saving the stale
form is refused with a reload message. This prevents silently overwriting the
other editor's order. Removing a sequence removes only its ordering metadata;
all sentences, pictures, vocabulary, contribution history and audio remain.

## Technical and release notes

`ReadingSequence` stores the dictionary, optional label and creator.
`ReadingSequenceItem` gives each member one integer position with a unique
sequence/position pair and a unique sentence membership. Transactional services
validate sentence type and dictionary ownership, serialize edits by locking the
dictionary, and increment `Dictionary.reading_revision`. They do not call AI or
audio providers. These positions prevent cycles and ambiguous previous/next
links without requiring authors to maintain reciprocal pointers.

Exports use format version **4**, including sequence labels, membership order
and creator attribution. Import tooling must understand the two new model
types and migration 0031; older servers cannot load those records. An export
remains an interchange package rather than a full operational backup.

Migration 0031 is additive. Existing dictionaries acquire no sequence until an
editor creates one. Follow the [schema preparation runbook](community-reading-sequences-deployment.md)
before installing the feature on an existing server. The usual code-only
installer must not cross the migration boundary.

Tests cover the 23-passage Dante case, six independent story starts, labels and
fallbacks, endpoint navigation, accepted-content visibility, editor permissions,
CSRF, stale edits, sentence transfers, removal, export preservation and interface
localisation. Schema helper tests include real SQLite migration and backup
verification against a disposable pre-release database. No live dictionary is
altered by those tests.
