import importlib.util
import json
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# 仓库里的 ops/buddy_bridge.py；在容器里跑时仓库挂在 /repo。
BRIDGE = next((p for p in (Path(__file__).resolve().parents[2] / 'ops/buddy_bridge.py', Path('/repo/ops/buddy_bridge.py')) if p.exists()), None)


@unittest.skipIf(BRIDGE is None, 'ops/buddy_bridge.py not found (backend tests run outside the repo)')
class BridgeTests(unittest.TestCase):
    def setUp(self):
        spec=importlib.util.spec_from_file_location('buddy_bridge_test',BRIDGE);self.m=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.m)
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.m.HOME=self.root;self.m.HUB=self.root/'hub'
        self.signals={s:signal.getsignal(s) for s in (signal.SIGINT,signal.SIGTERM)}
    def tearDown(self):
        for s,h in self.signals.items():signal.signal(s,h)
        self.temp.cleanup()
    def test_missing_credentials_registers_and_reports_failure(self):
        self.assertEqual(self.m.main(),1)
        reg=json.loads((self.m.HUB/'registry/infohub-buddy-bridge.json').read_text());self.assertTrue(reg['config']['fields'])
        r=json.loads((self.m.HUB/'runs/infohub-buddy-bridge.jsonl').read_text());self.assertEqual(r['status'],'fail');self.assertIn('missing',r['note'])
    def test_target_rejects_shell_or_option_injection(self):
        config=self.m.HUB/'config';config.mkdir(parents=True)
        for host in ['-oProxyCommand=x','example;command','host/user']:
            (config/'infohub-buddy-bridge.env').write_text('BUDDY_SSH_HOST='+host)
            with self.assertRaises(ValueError):self.m.config()
    def test_ssh_exit_is_nonzero_and_only_binds_remote_loopback(self):
        cfg=self.root/'.config/infohub';cfg.mkdir(parents=True)
        for f in ['buddy-bridge_ed25519','buddy-bridge_known_hosts']:(cfg/f).write_text('test-only')
        (self.m.HUB/'config').mkdir(parents=True);(self.m.HUB/'config/infohub-buddy-bridge.env').write_text('BUDDY_SSH_HOST=buddy.example.com')
        with patch.object(self.m.subprocess,'Popen') as run:
            run.return_value.wait.return_value=0
            self.assertEqual(self.m.main(),1)
            args=run.call_args.args[0];self.assertIn('127.0.0.1:18100:127.0.0.1:8100',args);self.assertIn('StrictHostKeyChecking=yes',args);self.assertIn('BatchMode=yes',args)
        r=json.loads((self.m.HUB/'runs/infohub-buddy-bridge.jsonl').read_text());self.assertEqual(r['status'],'fail')

if __name__=='__main__':unittest.main()
