"""Menu photo processing: shrink every upload to a small WebP before it is stored."""
import io
import re
import uuid

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from PIL import Image, ImageOps

MAX_SIDE = 1200
QUALITY = 80
MAX_UPLOAD_MB = 15
FOLDER = 'menu'
UNREADABLE = 'Please upload a JPEG, PNG or WebP photo.'
_PROCESSED = re.compile(rf'^{FOLDER}/[0-9a-f]{{32}}\.webp$')


def validate_upload(upload):
    """Model-field validator: a new upload must be small enough and a photo Pillow can read."""
    if getattr(upload, '_committed', False):
        return  # already stored, not a new upload
    if upload.size > MAX_UPLOAD_MB * 1024 * 1024:
        raise ValidationError(f'Photo is too large (max {MAX_UPLOAD_MB} MB).')
    check_readable(upload)


def check_readable(f):
    """Raise ValidationError unless the whole photo decodes.

    Django's own check only reads the header, so a cut-off upload would get through
    and then fail when it is resized.
    """
    try:
        f.seek(0)
        with Image.open(f) as img:
            img.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValidationError(UNREADABLE)
    finally:
        f.seek(0)


def in_folder(name):
    """True for a file directly inside the menu photo folder."""
    return name.startswith(f'{FOLDER}/') and '/' not in name[len(FOLDER) + 1:]


def is_processed(name):
    """True for a photo this module produced (random name, WebP)."""
    return bool(_PROCESSED.match(name))


def compress(upload):
    """Return a new WebP file, longest side at most MAX_SIDE, with a random name."""
    upload.seek(0)
    img = ImageOps.exif_transpose(Image.open(upload))  # turn phone photos upright
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    # Drop EXIF and XMP: phone photos often carry the GPS location they were taken at.
    # The colour profile is kept so colours still look right.
    img.save(buf, 'WEBP', quality=QUALITY, exif=b'', xmp=b'')
    return ContentFile(buf.getvalue(), name=f'{uuid.uuid4().hex}.webp')


def delete_later(name):
    """Delete a stored photo once the current database transaction commits."""
    transaction.on_commit(lambda: default_storage.delete(name))
