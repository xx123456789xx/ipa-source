import base64
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import unittest
from unittest import mock
import urllib.error

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'publish_vault.py'
SPEC = importlib.util.spec_from_file_location('publish_vault_under_test', SCRIPT)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def sample_source():
    return {'name': 'AltStore Gallery', 'apps': [
        {'name': 'Reloc', 'bundleIdentifier': 'dev.reloc.ios',
         'downloadURL': 'https://github.com/Reukix/Reloc/releases/download/v1.0.7/Reloc.ipa',
         'versions': [{'version': '1.0.7',
                       'downloadURL': 'https://github.com/Reukix/Reloc/releases/download/v1.0.7/Reloc.ipa'}]},
        {'name': 'Other', 'bundleIdentifier': 'com.example.other',
         'downloadURL': 'https://example.com/other.ipa',
         'versions': [{'version': '1.0', 'downloadURL': 'https://example.com/other.ipa'}]},
    ]}


class VariantTests(unittest.TestCase):
    def test_self_hosted_urls_rewritten(self):
        variant = module.private_variant(sample_source())
        reloc = variant['apps'][0]
        self.assertEqual(reloc['downloadURL'], 'https://%%HOST%%/%%SECRET%%/Reloc-1.0.7.ipa')
        self.assertEqual(reloc['versions'][0]['downloadURL'],
                         'https://%%HOST%%/%%SECRET%%/Reloc-1.0.7.ipa')

    def test_other_apps_untouched(self):
        variant = module.private_variant(sample_source())
        self.assertEqual(variant['apps'][1], sample_source()['apps'][1])

    def test_input_is_not_mutated(self):
        source = sample_source()
        module.private_variant(source)
        self.assertTrue(source['apps'][0]['downloadURL'].startswith('https://github.com/'))


class PushTests(unittest.TestCase):
    def test_unchanged_content_is_not_pushed(self):
        content = b'{"apps": []}\n'
        current = {'sha': 'abc',
                   'content': base64.b64encode(content).decode('ascii')}
        with mock.patch.object(module, '_request', return_value=current) as req:
            self.assertEqual(module.push_variant('tok', 'o/r', content), 'unchanged')
        self.assertEqual(req.call_count, 1)

    def test_changed_content_updates_with_sha(self):
        current = {'sha': 'abc',
                   'content': base64.b64encode(b'old').decode('ascii')}
        calls = []

        def fake_request(method, url, token, payload=None):
            calls.append((method, payload))
            return current if method == 'GET' else {}

        with mock.patch.object(module, '_request', side_effect=fake_request):
            self.assertEqual(module.push_variant('tok', 'o/r', b'new'), 'updated')
        put = [p for m, p in calls if m == 'PUT'][0]
        self.assertEqual(put['sha'], 'abc')
        self.assertEqual(base64.b64decode(put['content']), b'new')

    def test_missing_file_is_created(self):
        def fake_request(method, url, token, payload=None):
            if method == 'GET':
                raise urllib.error.HTTPError(url, 404, 'not found', None, None)
            return {}

        with mock.patch.object(module, '_request', side_effect=fake_request):
            self.assertEqual(module.push_variant('tok', 'o/r', b'new'), 'created')


class MainTests(unittest.TestCase):
    def test_skips_without_token(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(module, 'push_variant') as push:
            self.assertEqual(module.main(), 0)
        push.assert_not_called()

    def test_vault_failure_is_a_warning_not_an_error(self):
        # Capture stdout: the ::warning:: line must not reach the CI log,
        # or GitHub registers it as a real annotation on every run.
        out = io.StringIO()
        with mock.patch.dict(os.environ, {'VAULT_TOKEN': 'tok'}, clear=True), \
             mock.patch.object(module, 'push_variant', side_effect=RuntimeError('boom')), \
             contextlib.redirect_stdout(out):
            self.assertEqual(module.main(), 0)
        self.assertIn('::warning::Private vault update failed (RuntimeError)',
                      out.getvalue())


if __name__ == '__main__':
    unittest.main()
