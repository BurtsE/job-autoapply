import base64
import binascii
import hashlib
import hmac
import time
import urllib.parse

from . import settings

SIGNATURE_LENGTH = 32
AUTOFILL_FRAGMENT_KEY = 'autoapply'
FILL_DATA_NAME = 'fill.json'
AUTOFILL_START_NAME = 'go'
QUEUE_LIFETIME = 24 * 60 * 60


def queue_link() -> str | None:
    """Give the owner a short-lived dashboard link, separate from any one job's permission."""
    if not is_enabled():
        return None
    expires = int(time.time()) + QUEUE_LIFETIME
    signature = _signature(f'queue\0{expires}')
    return f"{settings.PHONE_ASSIST_BASE_URL.rstrip('/')}/queue/{expires}/{signature}"


def valid_queue_link(expires: str, signature: str) -> bool:
    return (
        is_enabled() and len(expires) <= 12 and expires.isascii() and expires.isdecimal()
        and int(expires) > time.time()
        and hmac.compare_digest(signature.encode(), _signature(f'queue\0{expires}').encode())
    )


def _signature(job_key: str) -> str:
    digest = hmac.new(settings.PHONE_ASSIST_SECRET.encode('utf-8'), job_key.encode('utf-8'), hashlib.sha256)
    return digest.hexdigest()[:SIGNATURE_LENGTH]


def is_enabled() -> bool:
    """Tell whether the phone flow is set up: it needs both the public address and the secret."""
    return bool(settings.PHONE_ASSIST_BASE_URL) and bool(settings.PHONE_ASSIST_SECRET)


def link_for(job_key: str) -> str | None:
    """Return the signed address of a job on the phone server, or None when the flow is off."""
    if not is_enabled():
        return None
    token = base64.urlsafe_b64encode(job_key.encode('utf-8')).decode('ascii').rstrip('=')
    return f"{settings.PHONE_ASSIST_BASE_URL.rstrip('/')}/{token}/{_signature(job_key=job_key)}"


def job_key_from(token: str, signature: str) -> str | None:
    """Return the job key of a link, or None when the token or the signature is bad."""
    if not is_enabled():
        return None
    try:
        padded = token + '=' * (-len(token) % 4)
        job_key = base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8')
    except (binascii.Error, UnicodeError):
        return None
    if not hmac.compare_digest(signature.encode('utf-8'), _signature(job_key=job_key).encode('utf-8')):
        return None
    return job_key


def autofill_link(apply_url: str, signed_link: str) -> str:
    """Return the apply link with the address of the fill data in its fragment; the browser never sends a fragment."""
    page_url = urllib.parse.urldefrag(apply_url).url
    return f'{page_url}#{AUTOFILL_FRAGMENT_KEY}={signed_link}/{FILL_DATA_NAME}'
