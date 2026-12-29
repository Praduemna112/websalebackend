"""Store uploaded photos as files, so API responses carry a short address instead of Base64 text."""
import base64
import hashlib

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

EXTENSIONS = {
    "data:image/jpeg;base64": "jpg",
    "data:image/png;base64": "png",
    "data:image/webp;base64": "webp",
    "data:image/gif;base64": "gif",
}


def save_data_image(value):
    """Turn a Base64 data URL into a file and return its address."""
    header, encoded = value.split(",", 1)
    data = base64.b64decode(encoded, validate=True)
    # Named after the content: the same photo is stored once, and browsers can cache it for good.
    name = f"uploads/{hashlib.sha256(data).hexdigest()}.{EXTENSIONS[header]}"
    if not default_storage.exists(name):
        name = default_storage.save(name, ContentFile(data))
    return f"{settings.MEDIA_URL}{name}"
