import io
import json
import unittest
from unittest.mock import patch
from facial_agent.cli import main
from media_support import envelope, photo


class CliTests(unittest.TestCase):
    def test_requires_authorized_envelope_and_removes_signed_urls_from_output(self):
        payload = envelope([photo(b'fixture')])
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()))
        response = {'state_code': 1, 'images': [{'photo_id': 'front', 'image': {'image_url': 'PRIVATE-SIGNATURE'}}]}
        with patch('sys.stdin', stdin), patch('sys.stdout', new_callable=io.StringIO) as stdout, \
                patch('facial_agent.cli.FacialAgentClient') as client:
            client.return_value.analyze.return_value = response
            self.assertEqual(main(['--url', 'https://internal.example']), 0)
        client.return_value.analyze.assert_called_once_with(payload)
        self.assertNotIn('PRIVATE-SIGNATURE', stdout.getvalue())
        self.assertIsNone(json.loads(stdout.getvalue())['images'][0]['image'])

    def test_invalid_request_does_not_expose_contents(self):
        stdin = io.TextIOWrapper(io.BytesIO(b'PRIVATE-INVALID-BODY'))
        with patch('sys.stdin', stdin), patch('sys.stderr', new_callable=io.StringIO) as stderr:
            self.assertEqual(main(['--url', 'https://internal.example']), 1)
        self.assertNotIn('PRIVATE', stderr.getvalue())
