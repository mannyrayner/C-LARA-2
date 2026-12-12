from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from community_dictionary.image_generation import BATCH_KEY
from community_dictionary.models import AudioStudy, ImageStudy, PhotoStudy
from community_dictionary.storage import delete_file


class Command(BaseCommand):
    help = 'Delete expired private photo/audio/generated-image drafts (run daily). Saved dictionary media is separate.'

    def handle(self, **options):
        from community_dictionary.models import PictureCapture
        from community_dictionary.capture import discard
        with transaction.atomic():
            expired = PictureCapture.objects.filter(expires_at__lte=timezone.now())
            discard(expired)
            count = expired.count()
            # Delete media on commit before deleting bookkeeping on a later run.
        expired.delete()
        self.stdout.write(f'Expired picture descriptions removed: {count}')
        self.expire(PhotoStudy, 'photo')
        self.expire(AudioStudy, 'audio')
        self.expire(ImageStudy, 'generated image')

    def expire(self, model, name):
        count = 0
        expired = model.objects.filter(expires_at__lte=timezone.now())
        if model is ImageStudy:
            expired = expired.filter(Q(usage__image_batch__retired__isnull=True) | Q(usage__image_batch__retired=False))
        for pk in expired.values_list('pk', flat=True).iterator():
            with transaction.atomic():
                study = expired.select_for_update().filter(pk=pk, expires_at__lte=timezone.now()).first()
                if study:
                    # Delete file first: a failed unlink must leave a row for the next run.
                    if study.file_path:
                        delete_file(study.file_path)
                    if model is ImageStudy and BATCH_KEY in study.usage:
                        study.usage[BATCH_KEY]['retired'] = True
                        if study.usage[BATCH_KEY]['state'] == 'queued':
                            study.usage[BATCH_KEY]['state'] = 'cancelled'
                        study.status = 'saved' if study.saved_contribution_id else 'discarded'
                        study.file_path = study.subject = study.style_description = study.prompt = ''
                        study.save(update_fields=['usage', 'status', 'file_path', 'subject', 'style_description', 'prompt'])
                    else:
                        study.delete()
                    count += 1
        self.stdout.write(f'Expired {name} studies removed: {count}')
