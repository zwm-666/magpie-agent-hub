import subprocess
from unittest.mock import patch
from hub.agents import Agent
from hub.settings import HubError
from test_hub import Fixture

class RecoveryTests(Fixture):
    def test_new_codex_does_not_require_resume_support(self):
        agent = Agent('codex', ['codex'], '--json')
        self.assertTrue(agent.capabilities()['send'])
        self.assertFalse(agent.capabilities()['resume'])
        agent.help_text = '--json-schema'
        self.assertFalse(agent.capabilities()['send'])

    def test_missing_install_reports_exact_problem(self):
        with self.assertRaises(HubError) as error:
            Agent('claude', []).argv()
        self.assertEqual(error.exception.code, 'agent_missing')
        self.assertIn('Claude', str(error.exception))

    def test_help_on_stderr_is_valid_and_resume_is_separate(self):
        agent = Agent('codex', ['codex'])
        results = [subprocess.CompletedProcess([], 0, '', '--json --model resume'),
                   subprocess.CompletedProcess([], 0, '', 'resume --json')]
        with patch('hub.agents.subprocess.run', side_effect=results):
            self.registry.probe_agent(agent)
        self.assertTrue(agent.capabilities()['send'])
        self.assertTrue(agent.capabilities()['resume'])

    def test_failed_reprobe_drops_stale_capabilities(self):
        agent = Agent('codex', ['codex'], 'resume --json')
        with patch('hub.agents.subprocess.run', return_value=subprocess.CompletedProcess([], 1, '', 'install.lock permission denied')):
            self.registry.probe_agent(agent)
        self.assertFalse(agent.capabilities()['send'])
        self.assertIn('权限', agent.problem)

    def test_reprobe_invalidates_cached_model_choices(self):
        self.registry.probing_enabled = True
        agent = self.registry.get('codex')
        agent.help_text = '--json --model'
        with patch('hub.native.read_models', return_value={'items': [{'id': 'old'}]}):
            self.assertEqual(self.registry.models('codex')['items'], [{'id': 'old'}])
        with patch('hub.agents.subprocess.run', side_effect=subprocess.TimeoutExpired('help', 1)):
            self.registry.probe_agent(agent)
        self.assertEqual(self.registry.models('codex')['items'], [])
        with patch('hub.agents.subprocess.run', return_value=subprocess.CompletedProcess([], 0, '--json --model', '')):
            self.registry.probe_agent(agent)
        with patch('hub.native.read_models', return_value={'items': [{'id': 'new'}]}):
            self.assertEqual(self.registry.models('codex')['items'], [{'id': 'new'}])

    def test_refresh_recovers_failed_probe_without_granting_history(self):
        self.registry.items['codex'].help_text = ''
        replacement = type(self.registry)(self.settings, probe=False)
        replacement.items['codex'] = Agent('codex', ['codex'], 'resume --json')
        with patch('hub.service.Registry', return_value=replacement):
            status = self.hub.refresh()
        self.assertTrue(next(a for a in status['agents'] if a['id'] == 'codex')['capabilities']['send'])
        self.assertFalse(self.settings.granted('codex'))
        self.assertIs(self.hub.jobs.registry, replacement)

    def test_refresh_refuses_to_replace_an_active_runner(self):
        result = self.hub.jobs.start('codex', 'WAIT', str(self.root))
        try:
            with self.assertRaises(HubError) as error:
                self.hub.refresh()
            self.assertEqual(error.exception.code, 'busy')
        finally:
            self.hub.jobs.get(result['job_id']).cancel()

    def test_status_during_refresh_uses_one_registry(self):
        old_target = 'docker:old/codex'
        self.registry.items[old_target] = Agent('codex', [])
        replacement = type(self.registry)(self.settings, probe=False)
        original_models = self.registry.models

        def models(key):
            if key == 'codex':
                self.hub.refresh()
            return original_models(key)

        with patch('hub.service.Registry', return_value=replacement), patch.object(self.registry, 'models', models):
            status = self.hub.status()
        self.assertEqual(set(status['models_by_agent']), {row['id'] for row in status['agents']})
        self.assertNotIn(old_target, self.hub.status()['models_by_agent'])

    def test_refresh_during_workspace_check_cannot_launch_a_stale_command(self):
        replacement = type(self.registry)(self.settings, probe=False)
        replacement.items['codex'] = Agent('codex', [])

        def check_workspace(path, runtime_id):
            self.hub.refresh()
            return path

        with patch('hub.service.Registry', return_value=replacement), patch.object(
                self.settings, 'workspace', check_workspace):
            with self.assertRaises(HubError) as error:
                self.hub.jobs.start('codex', 'hello', str(self.root))
        self.assertEqual(error.exception.code, 'busy')
        self.assertFalse(self.hub.jobs.items)

    def test_unavailable_remote_metadata_does_not_break_agent_status(self):
        with patch.object(self.hub.history, 'metadata_paths', side_effect=HubError('runtime_error','missing Python'), create=True):
            status=self.hub.status()
        self.assertTrue(status['agents'])
        self.assertTrue(all(paths == [] for paths in status['history_metadata_paths'].values()))
