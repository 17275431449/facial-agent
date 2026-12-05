"""Validate actual image bytes independently of transport metadata."""

import hashlib
from io import BytesIO
from PIL import Image

MAX_FILES = 5
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_BODY_BYTES = 128 * 1024
MAX_PIXELS = 20_000_000


def validate_image(data: bytes, mime: str, sha256: str | None = None, *, minimum_side: int = 32) -> None:
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise ValueError('单张照片不得超过5MB')
    if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError('图片摘要不匹配')
    with Image.open(BytesIO(data)) as image:
        if image.format not in ('JPEG', 'PNG', 'WEBP') or Image.MIME[image.format] != mime:
            raise ValueError('图片格式不匹配')
        if image.width * image.height > MAX_PIXELS:
            raise ValueError('单张照片不得超过2000万像素')
        if getattr(image, 'n_frames', 1) != 1:
            raise ValueError('请上传静态照片')
        if min(image.size) < minimum_side:
            raise ValueError('照片尺寸低于要求')
        image.verify()
    with Image.open(BytesIO(data)) as image:
        image.load()
