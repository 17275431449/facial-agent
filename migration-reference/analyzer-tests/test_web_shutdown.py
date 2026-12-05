"""The replacement signed API drains real SIGTERM while a synthetic batch runs."""
from http.client import HTTPConnection
from io import BytesIO
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from PIL import Image
from media_support import envelope, photo, signed


class ApiShutdownTests(unittest.TestCase):
    def test_sigterm_waits_for_batch_and_closes_locator(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', 0))
                port = probe.getsockname()[1]
            script = r'''
import sys, time
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
from PIL import Image
from support import test_analyzer, test_index, completion_for_payload
from media_support import FixtureReader, FixtureArtifacts, SECRET
from facial_agent import ConsultationAgent
from facial_agent.api import create_app
import uvicorn
root = Path(sys.argv[2])
agent = ConsultationAgent('/missing.ttf', analyzer=test_analyzer(), knowledge_index=test_index())
original = agent.analyze
def slow(*args, **kwargs):
    (root/'entered').write_text('yes')
    deadline = time.monotonic() + 10
    while not (root/'release').exists():
        if time.monotonic() > deadline:
            raise RuntimeError('test release timeout')
        time.sleep(.01)
    result = original(*args, **kwargs)
    (root/'finished').write_text('yes')
    return result
agent.analyze = slow
agent.analyzer.locator.close = lambda: (root/'closed').write_text('yes')
buffer = BytesIO()
Image.new('RGB', (400, 400), 'gray').save(buffer, 'PNG')
with patch('facial_agent.api.ConsultationAgent', return_value=agent), \
     patch('facial_agent.api.ImageFont.truetype', return_value=object()), \
     patch('facial_agent.vision.request_completion', side_effect=completion_for_payload):
    app = create_app(reader=FixtureReader(buffer.getvalue()), artifact_client=FixtureArtifacts(), service_secret=SECRET, env_file='/dev/null')
    uvicorn.run(app, host='127.0.0.1', port=int(sys.argv[3]), access_log=False, timeout_graceful_shutdown=15)
'''
            process = subprocess.Popen(
                [sys.executable, '-c', script, str(Path(__file__).parent.resolve()), directory, str(port)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env={**os.environ, 'PYTHONUNBUFFERED': '1'},
            )
            results, caller = [], None
            try:
                ready = False
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        connection = HTTPConnection('127.0.0.1', port, timeout=.2)
                        connection.request('GET', '/health/ready')
                        response = connection.getresponse()
                        ready = response.status == 200
                        response.read()
                        connection.close()
                        if ready:
                            break
                    except OSError:
                        pass
                    time.sleep(.03)
                self.assertTrue(ready, 'API did not become ready')
                buffer = BytesIO()
                Image.new('RGB', (400, 400), 'gray').save(buffer, 'PNG')
                call = signed(envelope([photo(buffer.getvalue())]))

                def submit():
                    connection = HTTPConnection('127.0.0.1', port, timeout=10)
                    try:
                        connection.request('POST', '/internal/v2/analyze', call['content'], call['headers'])
                        response = connection.getresponse()
                        results.append((response.status, response.read()))
                    finally:
                        connection.close()

                caller = threading.Thread(target=submit)
                caller.start()
                deadline = time.monotonic() + 5
                while not (root/'entered').exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue((root/'entered').exists())
                process.send_signal(signal.SIGTERM)
                with self.assertRaises(subprocess.TimeoutExpired):
                    process.wait(timeout=.15)
                self.assertFalse((root/'closed').exists(), 'locator closed while batch was active')
                (root/'release').write_text('yes')
                caller.join(8)
                stdout, stderr = process.communicate(timeout=8)
                self.assertIn(process.returncode, (0, -signal.SIGTERM), stdout + stderr)
                self.assertFalse(caller.is_alive())
                self.assertEqual(results[0][0], 200)
                self.assertTrue((root/'finished').exists())
                self.assertTrue((root/'closed').exists())
            finally:
                (root/'release').write_text('yes')
                if process.poll() is None:
                    process.kill()
                process.communicate()
                if caller is not None:
                    caller.join(6)
