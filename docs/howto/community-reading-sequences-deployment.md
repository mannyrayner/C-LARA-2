# One-time reading-sequence schema preparation

Reading sequences require migration **0031_reading_sequences**: one revision
column on Dictionary and two ordering tables. It does not rewrite existing
content, create reading sequences or call providers.

The schema-only preparation commit is:

`ab461418d32e9ad2e223686e6829eea8fc483b34`

The later feature commit contains the UI and reader services. Keep that two-step
boundary: the current Actions/SSM code installer must not cross migrations.
Do not change deployment policy, controller allowlists or IAM to install this
feature. Schema preparation is a separate, explicit host operation using the
already trusted controller, as with the previous schema releases.

## Before scheduling preparation

- Merge the reviewed feature branch while retaining the preparation commit in
  main's ancestry. A squash or rebase that discards that commit requires a newly
  reviewed preparation commit and updated instructions.
- Confirm green CI and test the exact candidate on disposable staging, including
  both member and visitor reading/navigation and the mobile ordering screen.
- Reconcile the currently installed laptop and AWS commits against fresh
  controller receipts and the release record. The example commands deliberately
  require `READING_EXPECTED_COMMIT` to be set to the verified installed commit;
  they do not guess a host's state or reuse another pending release's expectation.
- Keep this preparation separate from an unrelated release already in progress.
  The application feature does not itself update private release requests.

## Laptop

Run in Cygwin, using the existing Windows virtual environment and installed
controller. Set `READING_EXPECTED_COMMIT` to the verified full installed SHA
before running the command. The helper stops and restarts the managed server;
do not start a second development server or Actions runner.

```bash
cd /home/github/c-lara-2
git fetch origin &&
git show ab461418d32e9ad2e223686e6829eea8fc483b34:ops/community_deploy/prepare_reading_sequence_schema.py > ../clara-deploy/prepare_reading_sequence_schema.py &&
./.venv/Scripts/python.exe -E ../clara-deploy/prepare_reading_sequence_schema.py \
  --controller ../clara-deploy/bin/runner.py \
  --config ../clara-deploy/laptop.json \
  --expected "${READING_EXPECTED_COMMIT:?Set the verified installed commit first}" \
  --commit ab461418d32e9ad2e223686e6829eea8fc483b34
```

Expect `status: prepared` in `reading-sequence-schema-receipt.json` in the
controller's configured state directory. Its `backups` subdirectory holds the
verified SQLite backup. Browsing should still work with the preceding UI.

The helper verifies origin, clean checkout, exact installed commit and ancestry;
acquires maintenance admission control, drains active work, stops the service,
then checks the exact migration hash and its three allowed operations. Other
pending migrations and dependency/controller/workflow changes cause refusal.
SQLite's backup is checked before migration; PostgreSQL applies the additive
DDL in the migration's transaction.

After successful preparation, publish a reviewed normal code-only release
request for the exact feature commit, with the laptop expectation set to this
preparation commit. Use the existing laptop installation and acceptance gates.

## AWS, after the normal staging and acceptance gates

Use the existing SSH/SSM terminal, with a freshly verified AWS installed commit
in `READING_EXPECTED_COMMIT`. Schedule the short restart normally.

```bash
sudo -iu ssm-user
cd /srv/C-LARA-2
umask 022
git fetch origin &&
git show ab461418d32e9ad2e223686e6829eea8fc483b34:ops/community_deploy/prepare_reading_sequence_schema.py > /var/lib/clara-deploy/prepare_reading_sequence_schema.py &&
/usr/bin/python3 /var/lib/clara-deploy/prepare_reading_sequence_schema.py \
  --controller /opt/clara-deploy/runner.py \
  --config /etc/clara-deploy.json \
  --expected "${READING_EXPECTED_COMMIT:?Set the verified installed commit first}" \
  --commit ab461418d32e9ad2e223686e6829eea8fc483b34
```

Then install the exact laptop-accepted feature commit through the existing
production workflow, expecting the preparation commit on AWS. The usual human
production gate still applies. Keep the schema receipt; do not treat code
installation alone as functional acceptance.

On a preparation failure after service stop, the helper attempts to restart the
previous code, retaining any newly added schema. It never reverses migration
0031. If recovery is uncertain it leaves maintenance enabled and records
`recovery_required`; inspect the private controller log before taking further
action. A code rollback is compatible with the additive schema.

## Functional checks

Create an unlabelled two-sentence sequence, verify direct Start reading, and add
a second labelled sequence to exercise the chooser. Check all four controls and
position indicators as both a member and a visitor. Confirm no control appears
for an unassigned sentence or an isolated singleton. Rename and reorder a
sequence, move a sentence between stories and dissolve a sequence; content,
pictures, word pages and audio must remain intact. Test on a narrow phone screen.
Only then arrange the real Dante/Verne entries in their agreed literary order.
