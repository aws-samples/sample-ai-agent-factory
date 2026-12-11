"""Offline lifecycle regressions for receipt-owned scheduled secret deletion.

Run from the blueprint directory with:
    python3 -m unittest discover -s scripts/owned-identity-broker \
        -p test_scheduled_secret_wait.py -v

All AWS responses, ledger rows and time values are synthetic. The real Native
adapter receives a fake client factory; it never constructs an SDK client.
"""
import copy
import unittest

import protocol
import runtime


class SyntheticSdkError(Exception):
    """Supply the response metadata consumed by the broker without an AWS SDK."""

    def __init__(self, response, operation_name):
        super().__init__(operation_name)
        self.response = response


def missing(service,status=None,request_id='synthetic-native-id'):
    metadata={'HTTPStatusCode':status if status is not None else (400 if service=='secretsmanager' else 404)}
    if request_id is not None:metadata['RequestId']=request_id
    return SyntheticSdkError({'Error':{'Code':'ResourceNotFoundException'},'ResponseMetadata':metadata},'SyntheticRead')
class Ledger:
    def __init__(self):self.rows={};self.changes=[]
    def read(self,key):return copy.deepcopy(self.rows.get(key))
    def claim(self,key,row):
        assert key not in self.rows;self.rows[key]={**copy.deepcopy(row),'pk':key,'revision':0};self.changes.append((key,None,row['state']))
    def transition(self,key,old,new,fields):
        row=self.rows[key];assert row['state']==old
        self.rows[key]={**row,**copy.deepcopy(fields),'state':new,'revision':row['revision']+1};self.changes.append((key,old,new))
class Harness:
    def __init__(self,mode='success',budget=None,margin=None,expire_sleep=False):
        self.time=1_000_000;self.sleeps=[];self.calls=[];self.mode=mode;self.margin=margin;self.expire_sleep=expire_sleep;self.secret_reads=0;self.secret_deleted=False;self.provider_deleted=False;self.identity_deleted=False
        tags={'deployment-scope':'fresh-security-remediation','application-id':'synthetic-test','tenant-id':'synthetic','agent-id':'synthetic','cost-centre':'test','environment':'nonprod'}
        config={'account':'111111111111','region':'eu-west-1','stage':'nonprod','owner':tags,'logicalResourceId':'InferenceProvider','stackName':'SyntheticLifecycle'}
        self.ledger=Ledger();self.engine=protocol.Engine(config,None,self.ledger,clock=lambda:self.time,sleep=self.sleep)
        self.adapter=runtime.Native('eu-west-1',factory=lambda service: self.client(service));self.engine.native=self.adapter
        if budget is not None:self.adapter.calls=budget
        e=self.engine;self.identity=e.prefix+'_0123456789ab';self.secret=e.secret_prefix+'synthetic';self.original_receipts={}
        for kind,name,arn in [('provider',e.provider,e.provider_arn),('identity',self.identity,e.identity_arn(self.identity))]:
            receipt={'httpStatus':201,'requestId':'synthetic-create','kind':kind,'name':name,'arn':arn,'requestTagsSha256':protocol.digest(tags)}
            if kind=='provider':receipt['managedSecretArn']=self.secret
            row={'allocation':e.allocation,'configSha256':e.config_hash,'stackId':'arn:aws:cloudformation:eu-west-1:111111111111:stack/SyntheticLifecycle/00000000-0000-0000-0000-000000000001','logicalResourceId':'InferenceProvider','kind':kind,'name':name,'arn':arn,'cfnRequestId':'00000000-0000-0000-0000-000000000002','state':'OWNED_TAGGED','creatorReceipt':receipt,'revision':3,'pk':e.owner_key(arn)}
            self.ledger.rows[row['pk']]=row;self.original_receipts[kind]=copy.deepcopy(receipt)
        self.event={'schema':1,'requestType':'Delete','stackId':row['stackId'],'logicalResourceId':'InferenceProvider','requestId':'00000000-0000-0000-0000-000000000003','physicalResourceId':e.provider+'|'+self.identity,'notAfter':self.time+500}
    def sleep(self,n):self.sleeps.append(n);self.time+=500 if self.expire_sleep else n
    def client(self,service):
        h=self
        class FakeClient:
            def __getattr__(self,method):return lambda **kwargs:h.dispatch(service,method,kwargs)
        return FakeClient()
    def dispatch(self,service,method,kwargs):
        self.calls.append((service,method,copy.deepcopy(kwargs)));e=self.engine
        if method=='get_oauth2_credential_provider':
            if self.provider_deleted:raise missing(service)
            return {'name':e.provider,'credentialProviderArn':e.provider_arn,'clientSecretArn':{'secretArn':self.secret}}
        if method=='get_workload_identity':
            if self.identity_deleted:raise missing(service)
            return {'name':self.identity,'workloadIdentityArn':e.identity_arn(self.identity)}
        if method=='list_tags_for_resource':return {'tags':e.tags}
        if method=='delete_oauth2_credential_provider':self.provider_deleted=True;return {'ResponseMetadata':{'HTTPStatusCode':204,'RequestId':'synthetic-provider-delete'}}
        if method=='delete_workload_identity':
            assert self.ledger.rows[e.owner_key(e.provider_arn)]['state']=='DELETED_ABSENT';self.identity_deleted=True;return {'ResponseMetadata':{'HTTPStatusCode':204,'RequestId':'synthetic-identity-delete'}}
        if method=='delete_secret':
            assert self.mode=='force' and kwargs=={'SecretId':self.secret,'ForceDeleteWithoutRecovery':True};self.secret_deleted=True;return {'ARN':self.secret,'ResponseMetadata':{'HTTPStatusCode':200,'RequestId':'synthetic-secret-delete'}}
        if method=='describe_secret':
            assert kwargs=={'SecretId':self.secret};self.secret_reads+=1
            if self.margin is not None and self.secret_reads==1:self.time=self.event['notAfter']-self.margin
            if self.mode=='initial_absence' or self.secret_deleted:raise missing(service)
            if self.mode=='force':return {'ARN':self.secret}
            if self.secret_reads>1:
                if self.mode=='nonnative':raise ValueError('synthetic')
                if self.mode=='accessdenied':raise SyntheticSdkError({'Error':{'Code':'AccessDeniedException'},'ResponseMetadata':{'HTTPStatusCode':403,'RequestId':'synthetic-denied'}},'DescribeSecret')
                if self.mode=='wrongstatus':raise missing(service,404)
                if self.mode=='missingrequest':raise missing(service,request_id=None)
                if self.mode=='wrongarn':return {'ARN':self.secret+'wrong','DeletedDate':123}
                if self.mode=='nodate':return {'ARN':self.secret}
                if self.mode=='driftdate':return {'ARN':self.secret,'DeletedDate':124}
                if self.mode=='drifttype':return {'ARN':self.secret,'DeletedDate':'123'}
                if self.mode=='success' and self.secret_reads==4:raise missing(service)
            return {'ARN':self.secret,'DeletedDate':123}
        raise AssertionError('Unexpected native route')
    def run(self):self.result=self.engine.handle(copy.deepcopy(self.event));return self.result
    def assert_receipts(self,test):
        for kind,name,arn in [('provider',self.engine.provider,self.engine.provider_arn),('identity',self.identity,self.engine.identity_arn(self.identity))]:test.assertEqual(self.ledger.rows[self.engine.owner_key(arn)]['creatorReceipt'],self.original_receipts[kind])
class Regression(unittest.TestCase):
    def held(self,h):
        r=h.run();self.assertFalse(r['ok']);self.assertFalse(r['automaticMutationRetryAllowed']);self.assertTrue(r['unknownOrPartialDispatchRequiresReadOnlyReconciliation']);self.assertFalse(h.identity_deleted);self.assertFalse(h.secret_deleted);h.assert_receipts(self)
        self.assertEqual(sum(m=='delete_oauth2_credential_provider' for _,m,_ in h.calls),1)
        self.assertEqual(h.ledger.rows[h.engine.owner_key(h.engine.provider_arn)]['state'],'DELETE_RESPONSE_RECEIVED');self.assertEqual(h.ledger.rows[h.engine.owner_key(h.engine.identity_arn(h.identity))]['state'],'OWNED_TAGGED')
    def test_scheduled_then_typed_absence(self):
        h=Harness();self.assertTrue(h.run()['ok']);self.assertEqual(h.secret_reads,4);self.assertEqual(h.sleeps,[5,5,5]);self.assertTrue(h.identity_deleted);self.assertFalse(h.secret_deleted);h.assert_receipts(self)
        self.assertEqual(h.ledger.rows[h.engine.request_key(h.event['requestId'])]['state'],'COMPLETE')
        self.assertEqual(sum(m=='delete_workload_identity' for _,m,_ in h.calls),1)
    def test_all_24_pending_no_replay(self):
        h=Harness('pending');self.held(h);self.assertEqual(h.secret_reads,24);self.assertEqual(h.sleeps,[5]*23);self.assertEqual(h.result['phase'],'provider-managed-secret-scheduled-absence-wait')
        before=list(h.calls);self.assertFalse(h.engine.handle(h.event)['ok']);self.assertEqual(h.calls,before)
    def test_error_and_drift_holds(self):
        for mode in ['nonnative','accessdenied','wrongstatus','missingrequest','wrongarn','nodate','driftdate','drifttype']:
            with self.subTest(mode=mode):
                h=Harness(mode);self.held(h);self.assertEqual(h.secret_reads,2);self.assertEqual(h.sleeps,[5])
    def test_wait_requires_full_margin(self):
        for margin in [4,5]:
            with self.subTest(margin=margin):
                h=Harness(margin=margin);self.held(h);self.assertEqual(h.secret_reads,1);self.assertEqual(h.sleeps,[])
    def test_sleep_expiry_no_new_native_read(self):
        h=Harness(expire_sleep=True);self.held(h);self.assertEqual(h.secret_reads,1);self.assertEqual(h.sleeps,[5]);self.assertFalse(h.result['failureLedgerAcknowledged'])
    def test_existing_immediate_absence_and_force_path(self):
        for mode,reads in [('initial_absence',1),('force',2)]:
            with self.subTest(mode=mode):
                h=Harness(mode);self.assertTrue(h.run()['ok']);self.assertEqual(h.secret_reads,reads);self.assertEqual(h.sleeps,[]);self.assertEqual(h.secret_deleted,mode=='force');self.assertTrue(h.identity_deleted);h.assert_receipts(self)
    def test_real_native_budget_prevents_more_dispatches(self):
        h=Harness(budget=235);self.held(h);self.assertEqual(h.adapter.calls,240);self.assertEqual(len(h.calls),5);self.assertEqual(h.secret_reads,1);self.assertEqual(h.sleeps,[5])
if __name__=='__main__':unittest.main(verbosity=2)
