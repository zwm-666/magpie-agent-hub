from unittest.mock import patch
from hub.settings import HubError
from test_hub import Fixture, SID

class ModelSelectionTests(Fixture):
    def test_default_does_not_override_native_model(self):
        result = self.hub.jobs.start('codex', 'hello', str(self.root))
        job = self.hub.jobs.get(result['job_id'])
        self.assertTrue(job.finished.wait(10))
        self.assertNotIn('--model', job.argv)

    def test_explicit_native_selection_is_forwarded(self):
        self.registry.items['codex'].help_text += ' --model'
        with patch.object(self.registry, 'models', return_value={'items':[{'id':'synthetic-native','name':'Synthetic'}]}):
            result = self.hub.jobs.start('codex', 'hello', str(self.root), model='synthetic-native')
        job = self.hub.jobs.get(result['job_id'])
        self.assertTrue(job.finished.wait(10))
        self.assertEqual(job.argv[-2:], ['--model', 'synthetic-native'])

    def test_default_resume_skips_model_lookup_and_override(self):
        self.grant()
        agent = self.registry.get('codex')
        agent.help_text += ' --model'
        agent.resume_help_text = '--json --model'
        with patch.object(self.registry, 'models', side_effect=AssertionError('default must not select a model')):
            for model in (None, ''):
                result = self.hub.jobs.start('codex', 'continue', str(self.root), SID, model=model)
                job = self.hub.jobs.get(result['job_id'])
                self.assertTrue(job.finished.wait(10))
                self.assertEqual(job.status, 'completed')
                self.assertEqual(job.argv[-2:], [SID, '-'])
                self.assertNotIn('--model', job.argv)

    def test_model_override_needs_exact_option_for_the_selected_subcommand(self):
        agent = self.registry.get('codex')
        agent.resume_help_text = '--json --model-provider'
        for sid, help_text in ((None, 'resume --json --model-provider'),
                               (SID, 'resume --json -m, --model <MODEL>')):
            agent.help_text = help_text
            with self.assertRaises(HubError) as error:
                agent.argv(sid, model='example')
            self.assertEqual(error.exception.code, 'unsupported_model')
        agent.resume_help_text = '--json --model=<MODEL>'
        self.assertEqual(agent.argv(SID, model='example')[-2:], ['--model', 'example'])

    def test_unknown_model_is_rejected_before_starting_cli(self):
        with patch.object(self.registry, 'models', return_value={'items':[]}):
            with self.assertRaises(HubError) as error:
                self.hub.jobs.start('codex', 'hello', str(self.root), model='invented-provider-model')
        self.assertEqual(error.exception.code, 'invalid_model')
        self.assertFalse(self.hub.jobs.items)

    def test_model_parameter_cannot_inject_flags(self):
        adapter = self.registry.items['codex']
        adapter.help_text += ' --model'
        with self.assertRaises(HubError):
            adapter.argv(model='--dangerously-bypass-approvals-and-sandbox')
