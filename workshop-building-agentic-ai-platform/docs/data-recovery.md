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

The FAST protections above are applied by the notebook `02-deploy-fast.ipynb`
when it deploys FAST. A FAST stack deployed with the terminal commands of the
Module 4 deploy page has PITR on the feedback table and nothing else of the
above: no deletion protection, no backup and no backup alarm, and its Cognito
user pool and AgentCore Memory are deleted with the stack.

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

## Teardown

CloudFormation retention protects the Registry records against a stack that is
deleted or replaced through CloudFormation alone. It is not a state to stay in:
the retained cluster still uses the stack's subnet group and parameter group,
so a delete of `workshop-registry-stack` through CloudFormation alone stops at
`DELETE_FAILED`, the VPC and its NAT Gateways stay and keep charging, and the
fixed names of the cluster and of its secrets fail the next deploy into the
same account and Region.

`./deploy-cfn.sh destroy` and `./deploy-cfn.sh cleanup` are the deliberate
removal, and they finish it. After CloudFormation has deleted what it deletes,
the script removes only what CloudFormation reports as kept (`DELETE_SKIPPED`)
for that stack and its nested stacks. It switches the cluster's deletion
protection off and deletes the cluster without a final snapshot, deletes the
stack again, deletes the two credential secrets without a recovery window and
schedules the encryption key for deletion in 30 days. The automated backups
are deleted with the cluster and cannot be recovered. The script names each
resource as it removes it. A retained resource of any other type is named and
left in place. It fails the run that deleted the stack; a later run, for which
the stack is already gone, names it again and does not fail for it.

`cleanup` deletes a stack only when its state is a failed one (`CREATE_FAILED`,
`ROLLBACK_COMPLETE`, `ROLLBACK_FAILED`, `UPDATE_FAILED`,
`UPDATE_ROLLBACK_FAILED`, `IMPORT_ROLLBACK_FAILED`, `DELETE_FAILED`), when a
delete of it is still running, or when it holds nothing but a change set that
was never executed (`REVIEW_IN_PROGRESS`). It never touches a healthy Registry
stack or its records, and it leaves a stack that CloudFormation is still
creating or updating: it names that stack, ends with a failure, and deletes
the stack on a later run only if its state is then a failed one. A Registry
stack in a failed state is deleted by `cleanup` as `destroy` deletes it, with
its cluster and its records.

A run can end before the teardown has finished: credentials expire, the wait
for CloudFormation gives up, the terminal is closed. Run the same command
again. For a stack that is already gone, the script reads what the three
stacks that were deleted last under that name retained, and deletes their
secrets once the cluster that each of them kept is confirmed gone. On that
path it deletes no cluster and schedules no key. A cluster that still exists
would be found by a name that a newer cluster can carry, and a key whose
scheduled deletion was cancelled to keep a snapshot looks the same as one that
was never scheduled. The script names both with the commands to remove them,
and a cluster that is left fails the run.

A deploy that follows an unfinished teardown fails on the secrets that are
still there, because their names are fixed. `cleanup` and `destroy` delete
that failed stack, and then look in the same way at what the stacks that were
deleted before it under the name retained.

The look-up has two ends. CloudFormation lists a deleted stack for 90 days,
and the script reads the three stacks that were deleted last under a name.
What an older stack retained is found by its name instead: step 3 of the
manual fallback on the cleanup page (`content/cleanup/index.en.md`) deletes
the two secrets by their names and says how to find the key. Step 3 is a
teardown of its own: it first deletes the stack `workshop-registry-stack` and
the cluster `workshop-registry` when they exist. Do not paste it while a
Registry deployment is in use. The secrets of those names then belong to that
deployment, and all that an older stack can have left is its key: a customer
managed key with the tag `Name=workshop-documentdb-kms` that is not the
`KmsKeyId` of the cluster in use.

To keep the Registry records, take a manual snapshot before the teardown:

```bash
aws docdb create-db-cluster-snapshot \
  --db-cluster-identifier workshop-registry \
  --db-cluster-snapshot-identifier workshop-registry-before-teardown
```

A manual snapshot is not deleted with the cluster. It is encrypted with the
cluster's key, and a snapshot whose key is deleted cannot be restored. To keep
the snapshot, cancel the key's deletion within the 30 days and enable the key
again; the script prints the key id and both commands. The scoped deploy
policies in `static/cfn/` allow neither the snapshot call nor these two key
calls, so use credentials that do.

The teardown also deletes the secrets, without a recovery window. When the
stack generated the cluster's password (the default), they hold its only copy.
`aws docdb restore-db-cluster-from-snapshot` takes no password, so set a new
one on the restored cluster with
`aws docdb modify-db-cluster --master-user-password`.
