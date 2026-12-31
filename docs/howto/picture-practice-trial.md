# Free picture practice

The trial covers **Describe a picture** for signed-in learners who already have access. It keeps the existing privacy, consent and daily limits. It pays for transcription, feedback, confirmation, pronunciation help and spoken feedback. Saved replays make no new requests. Other activities retain their existing billing rules.

## Release and operation

Ship this separately from the recorded-audio installation. Apply community_dictionary migration 0034 before serving the new code. It adds two tables and leaves existing entries and accounts alone. A fresh database keeps ordinary billing until an operator enables sponsorship.

1. Use simulated providers on test systems. Enable real sponsorship on **one production database only**. A database clone has its own copy of the allowance. Disable outbound calls before opening any restored copy and reconcile the ledger before using a restored database for live calls.
2. Confirm that the web app and all workers use the same release, database, project key and supported model prices. Drain work accepted under earlier consent.
3. Run `python manage.py picture_practice_trial enable` once. Check the notice, consent and privacy text with a zero-credit account. A typed response and a spoken response should return feedback without a debit. Compare the allowance before and after each, including after replay.
4. Use `python manage.py picture_practice_trial status` for the committed amount, outstanding holds, participants and return visits. The counts represent accounts that requested review and those that did so on at least two different Adelaide dates. They include interrupted reviews and cannot establish learning outcomes. The ledger stores a keyed participant code and stage reference, with no words, pictures, audio or credentials.
5. Use `python manage.py picture_practice_trial pause` to suspend new calls. Re-enabling never replenishes the fund. A deliberate `paid` command restores ordinary billing with fresh consent. Never roll back to an older worker while sponsored attempts are pending. Preserve the ledger across releases.

The trial pauses when there is insufficient room for another review, or at the start of 1 March 2027 in Adelaide. A temporarily outstanding reservation may settle for less and free room for another request. A change in mode invalidates old approvals. An unexpected overrun blocks further admissions for investigation.

## What the ceiling measures

The application authorises at most USD 100 across all participants, dictionaries and workers. A conditional database write reserves funds in the same transaction that claims each stage. No external call starts until that transaction commits. A missing response, uncertain usage or a crash keeps the reservation. Deleting an attempt cannot release funds. A duplicate claim rolls back its increment.

The accounting unit is one millionth of a US dollar. The feedback allowance assumes one thumbnail up to 1024 pixels per side, a short text and the existing 2,600-token output limit. Recognition uses the higher audio input rate for all returned input tokens. Supported feedback rates are bounded at USD 2 and 10 per million input and output tokens. Review these allowances before changing models, request sizes, prices or retry behaviour.

Speech has no exact token receipt here. Reserve USD 0.10 per synthesis for up to two takes of at most 255 characters each, plus a separate pronunciation guidance allowance. Retain the allowance for each attempted take, even if the duration estimate is lower. The committed amount is deliberately conservative and can exhaust the trial early. It is an application budget, not a provider-enforced invoice limit. Reconcile against provider usage before extending the trial.
