# OSS binary object storage

Shared Node infrastructure for private, immutable binary objects. Business owners authorize
each operation before using this package; object references enforce institution and deployment
prefix boundaries. PostgreSQL retains ownership, permissions, versions and deletion state.

Uploads require OSS server-side encryption and private ACL. The SDK verifies the bucket has
never enabled versioning before writes and deletes; enabled/suspended versioning or an
unverifiable policy fails closed instead of mistaking a delete marker for physical erasure. Images are stored as binary, never
Base64/JSON. Reads verify length and SHA-256. Signed external URLs expire within ten minutes
and must not be persisted or logged. Missing configuration or OSS failure never falls back to
database blobs, local files or public URLs. Environment loading belongs to the deployment layer.

Configuration template: `deploy/storage/oss/env.example`. Only explicit injected stores may
be used by unit tests; there is no automatic memory fallback.
