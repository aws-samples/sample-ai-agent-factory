# Persistent data recovery

All platform tables keep PITR, deletion protection, and CloudFormation retention
by default, including environments named `dev`. The stack schedules daily backups
at 06:00 UTC into an encrypted retained vault. Daily recovery points expire after
35 days. The service role selects only the fifteen platform tables and cannot
restore a table.

`disposable_tables=true` is an explicit CDK context option for temporary
`dev`, `test`, `sandbox`, `preview`, or `ephemeral` fixtures. It disables table
retention/protection and omits the backup plan. Do not set it on a deployment
containing records you need to keep. `AGENTCORE_ALLOW_DESTROY` controls other
environment resources; it does not disable persistent table protection.

The existing platform SNS topic receives failed-backup and missed-backup alarms.
Subscribe an operator destination and confirm delivery. A missed-backup alarm
requires two daily periods below fifteen completed jobs. Confirm the first full
scheduled cycle; a deployed plan alone does not prove backups succeeded.

## Isolated restore drill

1. Confirm the intended account, Region, source table ARN, backup vault, and
   recovery point. Check its creation time, completion status, encryption key,
   and retention. Record the recovery point ARN and restore target in a private
   operation journal before mutation.
2. Restore into a unique temporary table, never over the live table. Grant the
   temporary restore service role only the chosen recovery point key and target
   table operations. Keep application principals out of the restored table.
3. Wait for the restore and table/index status to become ready. Compare record
   counts and private record digests against a stable snapshot from the chosen
   point, then compare keys, attribute types, indexes, billing mode, and
   encryption. Restore TTL, PITR and required tags explicitly: these settings
   must be checked independently of the restored records.
4. Verify the application role cannot access the temporary table and that the
   restore role has no access to unrelated targets. Save safe pass/fail evidence
   without record contents, tokens or keys.
5. After review, delete only the journaled temporary table and role. Retain the
   recovery point. Confirm the live table's ARN and protection settings did not
   change. Record the elapsed restore time and recoverable point in the runbook.

For an actual recovery, isolate writes first, restore beside the original,
validate records and tenant ownership, and prepare a reviewed application
cutover. Never adopt a table based only on its name, or delete the original to
make room for a restore.

## Existing history

PITR and new scheduled backups protect data from their actual available recovery
windows. They do not reconstruct records deleted before those windows.

The earlier account1 repair recreated fourteen missing tables empty; no historical
recovery points were found. Original records require an authentic upstream system,
export, or other retained copy. Application logs and CloudTrail may help identify
operations but are not complete table backups.

The earlier account2 repair restored fifteen tables and 393 items from the
available November 19–20, 2026 snapshots. Records written after those snapshots
remain unverified unless another authentic source provides them. Preserve those
snapshots and document that gap; do not label newly created test records as
recovered history.
