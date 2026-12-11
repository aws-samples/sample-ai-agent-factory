# Alarm topic for the Agent Factory Portal (example)

The portal stack creates two Amazon CloudWatch alarms when a cell enables containment, and one when billed cost is switched on (`agenticai/portalCost=true`):

| Alarm                      | Created with | Goes to ALARM when                                                                                  |
| -------------------------- | ------------ | --------------------------------------------------------------------------------------------------- |
| `SweepDeadLettersAlarm`    | Containment  | A background containment sweep failed twice and was set aside in the dead-letter queue.             |
| `SweepBacklogAlarm`        | Containment  | The oldest waiting sweep has waited for an hour or more.                                            |
| `CostCollectorErrorsAlarm` | Billed cost  | A run of the scheduled cost collector failed. The portal keeps showing the last snapshot it stored. |

The stack creates no Amazon SNS topic and no subscription. The topic is provided by an operator, like the log keys, and its ARN is passed to the `agent-factory-portal` stage as `agenticai/portalAlarmTopicArn`. Without it the alarms exist and record their state, and nobody is told.

The cost alarm reports a failed run and returns to OK some minutes later, so a notification means that one collection did not finish. The next scheduled run tries again, and the cost page of the portal says how old its snapshot is.

`template.yaml` is one way to provide that topic. It is an example: it is not part of any stage, and it is deployed by an administrator of the Platform account, not by the portal's scoped CloudFormation execution role.

## What the template creates

- An Amazon SNS topic named `agenticai-portal-alarms-<Environment>`.
- A topic policy with two statements. Amazon CloudWatch may publish, only for alarms of the same account whose name starts with `AgenticAI-AgentFactoryPortal-<Environment>-`. The portal stack does not name its alarms, so AWS CloudFormation names them after the stack, and that prefix is the stack's name. Publishing without TLS is denied.
- With `ValidationInbox=true`: an Amazon SQS queue named `agenticai-portal-alarm-inbox-<Environment>` (SQS managed encryption, messages kept for one day), a queue policy under which only a delivery from this topic puts a message in the queue, and a subscription of the queue to the topic with raw message delivery off. A validation run reads the notifications from this queue. Leave it `false` for a topic that people subscribe to.

The template creates no subscriber for people (email, chat or paging). Add your own subscriptions to the topic.

## Parameters

| Parameter         | Values              | Default | Meaning                                                                                                                                                                     |
| ----------------- | ------------------- | ------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Environment`     | `nonprod`, `prod`   | none    | The portal environment whose alarms publish to the topic.                                                                                                                   |
| `KmsKeyArn`       | a key ARN, or empty | empty   | Customer managed key that encrypts the topic, single-Region or multi-Region (a key id that starts with `mrk-`). Empty means the topic is not encrypted with a key of yours. |
| `ValidationInbox` | `true`, `false`     | `false` | Also create the inbox queue and its subscription.                                                                                                                           |

## Outputs

| Output          | Meaning                                                                      |
| --------------- | ---------------------------------------------------------------------------- |
| `TopicArn`      | Pass to the `agent-factory-portal` stage as `agenticai/portalAlarmTopicArn`. |
| `InboxQueueUrl` | Only with `ValidationInbox=true`: the queue a validation run reads.          |

## Encryption

- Do not encrypt the topic with the AWS managed key `alias/aws/sns`. Amazon CloudWatch alarms cannot publish to a topic encrypted with that key, because its key policy cannot be changed to allow them.
- With a customer managed key, the key policy must allow the service principal `cloudwatch.amazonaws.com` to use `kms:GenerateDataKey*` and `kms:Decrypt`. The template does not create or change a key.

These two statements come from the service documentation and have not yet been proven by a live run of this example with an encrypted topic.

## Deploy

Deploy in the Platform account, in the Region of the portal stack (the stage refuses a topic of another Region):

```bash
aws cloudformation deploy \
  --stack-name agenticai-portal-alarm-topic-<ENVIRONMENT> \
  --template-file examples/agent-factory-portal-alarm-topic/template.yaml \
  --parameter-overrides Environment=<ENVIRONMENT> \
  --region <REGION>
```

Read the `TopicArn` output, then deploy the portal stage again with:

```bash
--context agenticai/portalAlarmTopicArn=<TopicArn>
```

Every alarm of the stack then carries the topic as its alarm action. No action is configured for the return to OK, so a notification means that someone must look.

## Remove

Deploy the portal stage without `agenticai/portalAlarmTopicArn` first, then delete this stack. Deleting the topic while the alarms still name it leaves the alarms without a working action.
