"""Known unexecuted rejections can wait; ambiguous mutations must never replay."""
import contextlib
import io
import json
import unittest
from unittest.mock import Mock

from ops.community_deploy import staging_job as job


class Rejected(Exception):
    def __init__(self,code='TooManyRequestsException',status=429,retry_after=None):
        super().__init__('private provider diagnostics must never be printed')
        self.response={'Error':{'Code':code},'ResponseMetadata':{'HTTPStatusCode':status}}
        if retry_after is not None:self.response['retryAfterSeconds']=retry_after


def reply(result=None,**extra):
    return {'Payload':io.BytesIO(json.dumps({'outcome':'processed','result':result or {'phase':'ready'}}).encode()),**extra}


class Clock:
    def __init__(self):self.now=100;self.waits=[]
    def __call__(self):return self.now
    def sleep(self,n):self.waits.append(n);self.now+=n


class InvokeTests(unittest.TestCase):
    def call(self,client,event,clock,**extra):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            try:return job.invoke(client,'fixed-live-alias',event,clock=clock,sleep=clock.sleep,**extra)
            finally:self.output=output.getvalue()
    def test_each_explicitly_rejected_action_uses_the_identical_request(self):
        for action in ('open','tick','deploy','close'):
            clock=Clock();client=Mock();client.invoke.side_effect=[Rejected(),reply()]
            event={'action':action,'lease_id':'same-original-lease'}
            self.assertEqual(self.call(client,event,clock),{'phase':'ready'})
            self.assertEqual(client.invoke.call_args_list[0],client.invoke.call_args_list[1])
            self.assertEqual(clock.waits,[1]);self.assertNotIn('private',self.output)
    def test_timeout_after_possible_mutation_is_never_retried(self):
        for action in ('open','deploy','close','tick'):
            clock=Clock();client=Mock();client.invoke.side_effect=TimeoutError('unknown result')
            with self.assertRaises(TimeoutError):self.call(client,{'action':action},clock)
            self.assertEqual(client.invoke.call_count,1);self.assertEqual(clock.waits,[])
    def test_error_code_and_http_status_must_both_match(self):
        for error in (Rejected(status=500),Rejected(code='ServiceException'),Rejected(status=None)):
            clock=Clock();client=Mock();client.invoke.side_effect=error
            with self.assertRaises(Rejected):self.call(client,{'action':'deploy'},clock)
            self.assertEqual(client.invoke.call_count,1);self.assertFalse(clock.waits)
    def test_function_error_or_refusal_is_not_a_preexecution_rejection(self):
        for value in (reply(FunctionError='Unhandled'),{'Payload':io.BytesIO(b'{"outcome":"refused","reason":"TooManyRequestsException"}')}):
            clock=Clock();client=Mock();client.invoke.return_value=value
            with self.assertRaises(RuntimeError):self.call(client,{'action':'deploy'},clock)
            self.assertEqual(client.invoke.call_count,1);self.assertFalse(clock.waits)
    def test_payload_read_timeout_does_not_reinvoke_and_closes_stream(self):
        stream=Mock();stream.read.side_effect=TimeoutError('accepted request, lost response')
        clock=Clock();client=Mock();client.invoke.return_value={'Payload':stream}
        with self.assertRaises(TimeoutError):self.call(client,{'action':'deploy'},clock)
        self.assertEqual(client.invoke.call_count,1);stream.close.assert_called_once();self.assertFalse(clock.waits)
    def test_rejection_budget_is_finite_and_never_turns_into_an_open_ended_wait(self):
        clock=Clock();client=Mock();client.invoke.side_effect=Rejected()
        with self.assertRaisesRegex(RuntimeError,'throttle_budget_exhausted'):
            self.call(client,{'action':'tick'},clock)
        self.assertEqual(client.invoke.call_count,7);self.assertEqual(sum(clock.waits),31)
    def test_retry_after_and_original_deadline_are_both_respected(self):
        clock=Clock();client=Mock();client.invoke.side_effect=Rejected(retry_after='30')
        with self.assertRaisesRegex(RuntimeError,'throttle_budget_exhausted'):
            self.call(client,{'action':'close'},clock)
        self.assertEqual(clock.waits,[30]);self.assertEqual(client.invoke.call_count,2)
        clock=Clock();client=Mock();client.invoke.side_effect=Rejected()
        with self.assertRaisesRegex(RuntimeError,'throttle_budget_exhausted'):
            self.call(client,{'action':'deploy'},clock,not_after=103)
        self.assertEqual(clock.waits,[1]);self.assertLess(clock.now,103)
    def test_expired_window_and_unverified_retry_delay_fail_closed(self):
        clock=Clock();client=Mock()
        with self.assertRaisesRegex(RuntimeError,'call_window_expired'):
            self.call(client,{'action':'deploy'},clock,not_after=100)
        client.invoke.assert_not_called()
        for delay in ('private string',1000,'-1'):
            client=Mock();client.invoke.side_effect=Rejected(retry_after=delay)
            with self.assertRaises(RuntimeError):self.call(client,{'action':'tick'},Clock())
            self.assertEqual(client.invoke.call_count,1)


class JobRegressionTests(unittest.TestCase):
    def run_job(self,steps,keep_open=False,browser=None):
        clock=Clock();client=Mock();calls=[]
        def invoke(**kwargs):
            calls.append(json.loads(kwargs['Payload']))
            item=steps.pop(0)
            if isinstance(item,Exception):raise item
            return reply(item)
        client.invoke.side_effect=invoke
        with contextlib.redirect_stdout(io.StringIO()):
            result=job.execute(client,'fixed-live-alias',{}, {},browser or (lambda _: {'outcome':'passed'}),
                clock=clock,sleep=clock.sleep,keep_open=keep_open)
        return result,calls
    def session(self,phase,**extra):
        return dict(phase=phase,lease_id='original',deadline=1000,commit='a'*40,request_id='321:22',**extra)
    def test_observation_throttle_recovers_browser_acceptance_inside_same_open_session(self):
        browser=Mock(return_value={'outcome':'passed'})
        result,calls=self.run_job([self.session('ready'),self.session('deploying'),Rejected(),
            self.session('testing',outcome='installed')],keep_open=True,browser=browser)
        self.assertEqual(result['outcome'],'passed');self.assertEqual(result['deadline'],1000)
        self.assertTrue(result['session_left_open_until_original_deadline']);browser.assert_called_once()
        self.assertEqual([v['action'] for v in calls],['open','deploy','tick','tick'])
    def test_cleanup_throttle_recovers_confirmed_stop_without_another_install(self):
        result,calls=self.run_job([self.session('ready'),self.session('testing',outcome='installed'),
            Rejected(),self.session('stopping'),self.session('closed')])
        self.assertEqual(result['outcome'],'passed');self.assertTrue(result['stop_confirmed'])
        self.assertEqual([v['action'] for v in calls],['open','deploy','close','close','tick'])
        self.assertEqual([v['lease_id'] for v in calls if v['action']=='close'],['original','original'])
    def test_preexecution_open_and_deploy_rejection_do_not_repeat_accepted_mutations(self):
        result,calls=self.run_job([Rejected(),self.session('ready'),Rejected(),
            self.session('testing',outcome='installed')],keep_open=True)
        self.assertEqual(result['outcome'],'passed');self.assertEqual(result['deadline'],1000)
        self.assertEqual([v['action'] for v in calls],['open','open','deploy','deploy'])
    def test_uncertain_cleanup_and_deployment_are_not_replayed(self):
        for steps,action in [([self.session('ready'),TimeoutError('unknown install'),self.session('closed')],'deploy'),
            ([self.session('ready'),self.session('testing',outcome='installed'),TimeoutError('unknown close')],'close')]:
            result,calls=self.run_job(steps)
            self.assertEqual(result['outcome'],'failed')
            self.assertEqual(sum(v['action']==action for v in calls),1)


if __name__=='__main__':unittest.main()
