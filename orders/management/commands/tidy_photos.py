import os

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand

from orders import photos
from orders.models import MenuItem


def format_mb(num_bytes):
    """A byte count as text, e.g. '1.4 MB'."""
    return f'{num_bytes / 1024 / 1024:.1f} MB'


class Command(BaseCommand):
    help = 'Shrink menu photos uploaded before compression existed, and delete unused photo files.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Make the changes (default: only report).')

    def readable(self, item):
        with item.photo.open('rb') as f:
            try:
                photos.check_readable(f)
                return True
            except ValidationError:
                return False

    def handle(self, *args, apply=False, **options):
        with_photo = MenuItem.objects.exclude(photo='')
        in_use = set(with_photo.values_list('photo', flat=True))
        files = default_storage.listdir(photos.FOLDER)[1] if default_storage.exists(photos.FOLDER) else []
        unused = [n for n in (f'{photos.FOLDER}/{f}' for f in files) if n not in in_use]

        to_shrink = []
        for item in with_photo:
            name = item.photo.name
            if photos.is_processed(name):
                continue
            if not photos.in_folder(name):
                self.stdout.write(f'Skipping "{item}": its photo {name} is outside {photos.FOLDER}/.')
            elif not default_storage.exists(name):
                self.stdout.write(f'Skipping "{item}": its photo file {name} is missing.')
            elif not self.readable(item):
                self.stdout.write(f'Skipping "{item}": its photo {name} is damaged and cannot be read.')
            else:
                to_shrink.append(item)

        before = sum(i.photo.size for i in to_shrink)
        freed = sum(default_storage.size(n) for n in unused)

        if not apply:
            self.stdout.write(f'Would shrink {len(to_shrink)} photo(s), {format_mb(before)} now.')
            self.stdout.write(f'Would delete {len(unused)} unused file(s), {format_mb(freed)}.')
            self.stdout.write('Nothing changed. Run again with --apply to do this.')
            return

        after = 0
        for item in to_shrink:
            with item.photo.open('rb') as f:
                item.photo = ContentFile(f.read(), name=os.path.basename(item.photo.name))
            item.save()  # compresses the new upload and deletes the old file
            after += item.photo.size
        for name in unused:
            default_storage.delete(name)

        self.stdout.write(f'Shrank {len(to_shrink)} photo(s): {format_mb(before)} -> {format_mb(after)}.')
        self.stdout.write(f'Deleted {len(unused)} unused file(s), {format_mb(freed)} freed.')
