# Workshop data recovery

The owned Registry DocumentDB cluster keeps 35 days of automated backups,
deletion protection, and CloudFormation retention. Its encryption key and
credential secrets also remain retained. The FAST feedback table has PITR,
deletion protection, and a daily encrypted backup retained for 35 days.
Use the deployed stack outputs and resource inventory to identify the exact
cluster, table, vault, role and encryption key; matching a resource name alone
does not establish ownership.

FAST Cognito users and AgentCore Memory remain retained when the stack is
removed. Retention is not a snapshot or export of those services. Memory events
still expire under the configured 30-day event policy. Cognito passwords cannot
be recovered by exporting user metadata.

Backup alarms route to an SNS topic. Confirm an operator subscription and test
delivery separately. An alarm action or successful manually started backup
does not prove notification delivery or the first scheduled backup cycle.

## DocumentDB restore drill

1. Record the intended account, Region, exact source cluster ARN, snapshot ARN,
   source secret version identifiers and encryption key in a private journal.
   Preserve a read-only record-count, index and canonical record-digest baseline.
2. Restore an owned snapshot into a unique private cluster beside the live
   cluster. Keep the same encryption key and compatible engine, subnet group and
   parameter group. Give the target a separate security group reachable only
   from the fixed validation function; exclude the application security groups.
3. Rotate only the temporary target password into a new temporary secret.
   The validation role may read only the exact source and target secrets.
   Database master credentials can write to the database: IAM simulation does
   not make those credentials read-only. Use fixed read-only validation code,
   restricted network access and isolated target resources.
4. Compare the restored records and indexes with the snapshot baseline.
   On an active source, preserve legitimate audit appends: compare the exact
   original audit record-digest multiset with current source membership, rather
   than assuming cursor order or requiring a globally unchanged audit count.
   Keep record contents, identifiers and detailed digest lists out of public
   reports.
5. Verify the application roles cannot read the new target credential. Confirm
   the source cluster ARN, endpoint, key, network settings and secret versions
   remain unchanged. Record the elapsed restore time and snapshot age.
6. Delete only the journaled temporary instance, cluster, drill snapshot and
   validation stack after acceptance. Preserve existing automated backups,
   source secrets, source data and unrelated resources.

For a real recovery, stop or isolate application writes, restore beside the
source, verify records and access controls, and prepare a reviewed cutover.
Do not overwrite or delete the live cluster to perform the validation.

## Feedback table restore drill

Restore an exact retained recovery point into a unique temporary table. Compare
counts and private record digests, key schema, indexes, billing mode and
encryption. Check TTL, PITR and tags separately; restoration does not establish
those settings automatically. Verify application roles cannot access the
temporary table, then delete only the owned target and temporary restore role.
Retain the recovery point and the live feedback table.

Backups protect only the recovery windows and retained copies that actually
exist. Missing historical records need an authentic upstream system, export or
other retained copy. Logs can help identify operations, but they are not a
complete database backup.
