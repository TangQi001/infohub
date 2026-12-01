import asyncio
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

from app.services.agents import registry


class FakeAgent:
    def __init__(self, delay=0):
        self.delay=delay;self.stream_calls=0;self.normal_calls=0

    @asynccontextmanager
    async def run_stream(self,*args,**kwargs):
        self.stream_calls+=1
        async def output():
            await asyncio.sleep(self.delay)
            return 'complete HTML page'
        yield SimpleNamespace(get_output=output,usage=lambda:SimpleNamespace(input_tokens=12,output_tokens=20))

    async def run(self,*args,**kwargs):
        self.normal_calls+=1
        return SimpleNamespace(output='normal result',usage=lambda:SimpleNamespace(input_tokens=1,output_tokens=2))


class AIPageTransportTests(unittest.TestCase):
    def run_agent(self,agent,purpose,timeout=1):
        provider=SimpleNamespace(enabled=True,api_key='test-only-value',use_proxy=False,pricing='{}')
        with patch.object(registry,'provider_by_name',return_value=provider),patch.object(registry,'_build',return_value=object()) as build,patch.object(registry,'record_usage') as usage:
            result=registry.run_agent(None,agent,'test',spec='test/model',purpose=purpose,timeout=timeout)
        return result,build.call_args,usage.call_args

    def test_only_ai_pages_stream_and_disable_sdk_retries(self):
        agent=FakeAgent()
        result,build,usage=self.run_agent(agent,'ai_page')
        self.assertEqual(result.output,'complete HTML page')
        self.assertEqual(agent.stream_calls,1);self.assertEqual(agent.normal_calls,0)
        self.assertTrue(build.kwargs['no_retries'])
        self.assertEqual(usage.kwargs['usage'].output_tokens,20)

    def test_other_purposes_keep_existing_transport(self):
        agent=FakeAgent()
        result,build,_=self.run_agent(agent,'summary')
        self.assertEqual(result.output,'normal result')
        self.assertEqual(agent.stream_calls,0);self.assertEqual(agent.normal_calls,1)
        self.assertFalse(build.kwargs['no_retries'])

    def test_page_generation_has_a_wall_clock_limit_and_records_failure(self):
        provider=SimpleNamespace(enabled=True,api_key='test-only-value',use_proxy=False,pricing='{}')
        agent=FakeAgent(delay=1)
        with patch.object(registry,'provider_by_name',return_value=provider),patch.object(registry,'_build',return_value=object()),patch.object(registry,'record_usage') as usage:
            with self.assertRaises(registry.ModelUnavailable):
                registry.run_agent(None,agent,'test',spec='test/model',purpose='ai_page',timeout=0.01)
            self.assertFalse(usage.call_args.kwargs['ok'])
            self.assertEqual(agent.stream_calls,1)
