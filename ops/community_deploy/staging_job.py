"""Short trusted GitHub job: original request -> deploy -> browser evidence -> stop."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time


THROTTLE_DELAYS=(1,2,4,8,8,8)
THROTTLE_WAIT_LIMIT=40


def call_note(action,event,attempt):
    # Finite operational metadata only. Never print payloads, aliases or errors.
    action=action if action in {'open','tick','deploy','close'} else 'other'
    print('CLARA_STAGING_CALL_V1 '+json.dumps({'schema':1,'action':action,
        'event':event,'attempt':attempt},sort_keys=True),flush=True)


def rejected_throttle(error):
    response=getattr(error,'response',None)
    return (type(response) is dict and type(response.get('Error')) is dict
        and response['Error'].get('Code')=='TooManyRequestsException'
        and type(response.get('ResponseMetadata')) is dict
        and type(response['ResponseMetadata'].get('HTTPStatusCode')) is int
        and response['ResponseMetadata']['HTTPStatusCode']==429)


def invoke(client,alias,event,*,clock=time.time,sleep=time.sleep,not_after=None):
    # Lambda's explicit429 means the function did not execute. Only that known
    # rejection may be retried; transport errors and function replies may hide
    # a completed mutation and must never be replayed here. SDK retries stay off.
    limit=clock()+THROTTLE_WAIT_LIMIT
    if not_after is not None:limit=min(limit,not_after)
    body=json.dumps(event).encode()
    for attempt in range(len(THROTTLE_DELAYS)+1):
        if clock()>=limit:raise RuntimeError('coordinator_call_window_expired')
        try:
            reply=client.invoke(FunctionName=alias,InvocationType='RequestResponse',Payload=body)
            break
        except Exception as error:
            if not rejected_throttle(error):
                call_note(event.get('action'),'invoke_unconfirmed',attempt+1)
                raise
            call_note(event.get('action'),'rejected_before_execution',attempt+1)
            if attempt==len(THROTTLE_DELAYS):
                raise RuntimeError('coordinator_throttle_budget_exhausted') from None
            retry_after=error.response.get('retryAfterSeconds')
            delay=THROTTLE_DELAYS[attempt]
            if retry_after is not None:
                if type(retry_after) is not str or not retry_after.isascii() or not retry_after.isdecimal() or len(retry_after)>3:
                    raise RuntimeError('coordinator_retry_delay_unverified') from None
                delay=max(delay,int(retry_after))
            if clock()+delay>=limit:
                raise RuntimeError('coordinator_throttle_budget_exhausted') from None
            sleep(delay)
    stream=reply['Payload']
    try:data=json.loads(stream.read(262144))
    finally:stream.close()
    if reply.get('FunctionError') or data.get('outcome')!='processed':
        call_note(event.get('action'),'coordinator_not_processed',1)
        raise RuntimeError('coordinator_request_not_processed')
    return data['result']


def execute(client,alias,event,environment,browser_check,clock=time.time,sleep=time.sleep,keep_open=False):
    session=invoke(client,alias,{'action':'open','event':event,'environment':environment},clock=clock,sleep=sleep)
    lease,deadline=session['lease_id'],session['deadline']
    report={'schema':1,'target':'staging','lease_id':lease,'deadline':deadline,
            'candidate':session['commit'],'request_id':session['request_id'],'outcome':'failed'}
    try:
        while session['phase']=='starting' and clock()<deadline-60:
            sleep(5);session=invoke(client,alias,{'action':'tick'},clock=clock,sleep=sleep,not_after=deadline-60)
        if session['phase']!='ready':raise RuntimeError('staging_not_ready')
        session=invoke(client,alias,{'action':'deploy','lease_id':lease},clock=clock,sleep=sleep,not_after=deadline-60)
        while session['phase']=='deploying' and clock()<deadline-60:
            sleep(5);session=invoke(client,alias,{'action':'tick'},clock=clock,sleep=sleep,not_after=deadline-60)
        if session.get('phase')!='testing' or session.get('outcome')!='installed':
            raise RuntimeError('staging_install_not_verified')
        report['browser']=browser_check(session['commit'])
        if report['browser'].get('outcome')!='passed':raise RuntimeError('staging_browser_failed')
        report['outcome']='passed'
    except Exception:
        report['reason']='deployment_or_browser_check_failed'
    finally:
        if keep_open and report['outcome']=='passed':
            report['session_left_open_until_original_deadline']=True
        else:
            try:
                limit=min(deadline+120,clock()+120)
                stopped=invoke(client,alias,{'action':'close','lease_id':lease},clock=clock,sleep=sleep,not_after=limit)
                while stopped['phase']=='stopping' and clock()<limit:
                    sleep(5);stopped=invoke(client,alias,{'action':'tick'},clock=clock,sleep=sleep,not_after=limit)
                report['stop_confirmed']=stopped['phase']=='closed'
            except Exception:
                report['stop_confirmed']=False
            if not report['stop_confirmed']:
                report['outcome']='failed';report['reason']='stop_unconfirmed_inspect_original_lease'
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('alias','region','hostname','secret-arn','fixture-bucket','report'):
        parser.add_argument('--'+key,required=True)
    parser.add_argument('--keep-open',action='store_true')
    args=parser.parse_args()
    report={'schema':1,'target':'staging','outcome':'failed','reason':'request_not_admitted'}
    try:
        import boto3
        from botocore.config import Config
        client=boto3.client('lambda',region_name=args.region,
            config=Config(connect_timeout=3,read_timeout=100,retries={'total_max_attempts':1}))
        event=json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
        environment={key:value for key,value in os.environ.items() if key in {
            'GITHUB_EVENT_NAME','GITHUB_REPOSITORY','GITHUB_REPOSITORY_ID','GITHUB_REF','GITHUB_SHA',
            'GITHUB_ACTOR_ID','GITHUB_ACTOR','GITHUB_TRIGGERING_ACTOR','GITHUB_RUN_ID','GITHUB_RUN_ATTEMPT',
            'GITHUB_REF_PROTECTED'}}
        def browser(expected):
            path=Path(args.report).with_name('browser-report.json')
            subprocess.run([os.sys.executable,str(Path(__file__).with_name('staging_browser.py')),
                '--base-url','https://'+args.hostname,'--secret-arn',args.secret_arn,
                '--fixture-bucket',args.fixture_bucket,'--expected',expected,'--region',args.region,
                '--report',str(path)],check=False,timeout=180)
            return json.loads(path.read_text())
        report=execute(client,args.alias,event,environment,browser,keep_open=args.keep_open)
    except Exception:
        pass
    Path(args.report).write_text(json.dumps(report,indent=2)+'\n')
    return 0 if report['outcome']=='passed' else 1


if __name__=='__main__':raise SystemExit(main())
