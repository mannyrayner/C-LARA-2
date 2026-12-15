"""Recording originals live outside the publicly served media tree."""
from pathlib import Path
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible

@deconstructible
class RecordingStorage(FileSystemStorage):
    @property
    def base_location(self):
        return getattr(settings, 'RECORDING_PRIVATE_ROOT',
                       Path(settings.BASE_DIR) / 'private_uploads' / 'recordings')

    @property
    def location(self):
        return str(Path(self.base_location).resolve())

    def url(self, name):
        raise ValueError('Recordings require an authenticated project media view.')
