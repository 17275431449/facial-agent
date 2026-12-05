"""Explicit nonpersistent transports used only by tests."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

from facial_agent.media import Artifact
from facial_agent.service_auth import issue_token
from facial_agent.uploads import validate_image

SECRET = 'test-facial-service-secret-with-32-bytes'


def photo(data, photo_id='front'):
    digest = sha256(data).hexdigest()
    return {'photo_id': photo_id, 'image_url': 'https://media.test/' + digest,
            'sha256': digest, 'mime_type': 'image/png'}


def envelope(photos):
    return {'schema_version': 'huamei.facial-provider-request.v2',
            'institution_id': 'test-hospital', 'request_id': '11111111-1111-4111-8111-111111111111',
            'job_id': '22222222-2222-4222-8222-222222222222',
            'execution_id': '11111111-1111-4111-8111-111111111111',
            'authorization_id': '33333333-3333-4333-8333-333333333333',
            'expires_at': (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            'artifact_token': 'test-execution-capability',
            'knowledge_ref': {'tenant_id': 'test-hospital', 'index_id': 'test-index', 'binding_version': 1,
                              'knowledge_domain': 'facial_analysis', 'knowledge_purpose': 'demo', 'manifest_sha256': 'a' * 64,
                              'embedding_model': 'fixture-embedding', 'revoked_item_ids': [],
                              'now': datetime.now(timezone.utc).isoformat()},
            'photos': photos}


def signed(payload):
    body = json.dumps(payload, ensure_ascii=False).encode()
    return {'content': body, 'headers': {'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + issue_token(SECRET, 'test-hospital', body)}}


class FixtureReader:
    def __init__(self, *files):
        self.files = {'https://media.test/' + sha256(data).hexdigest(): data for data in files}
        self.calls = []

    def read(self, item, *, expires_at):
        self.calls.append(item.photo_id)
        data = self.files[item.image_url]
        validate_image(data, item.mime_type, item.sha256)
        return data


class FixtureArtifacts:
    def __init__(self):
        self.uploads = []
        self.files = {}

    def publisher(self, request, item):
        def publish(data, mime, purpose):
            digest = sha256(data).hexdigest()
            artifact = Artifact('https://media.test/artifact/' + digest, digest, mime, len(data))
            self.uploads.append((item.photo_id, purpose, asdict(artifact)))
            self.files[artifact.image_url] = data
            return artifact
        return publish
