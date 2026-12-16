"""Single-claim extraction of a frozen, approved project recording review."""
from pathlib import Path

from django.db import transaction
from django.utils import timezone
from pipeline.recorded_audio_media import extract_reviewed_recording
from .models import RecordingImport, RecordingReview


def extract_recording(import_id):
    # Repeated queue delivery cannot start a second extraction.
    if not RecordingImport.objects.filter(pk=import_id, status='queued').update(
            status='running', updated_at=timezone.now()):
        return
    job = RecordingImport.objects.select_related('review__project', 'requested_by').get(pk=import_id)
    try:
        from .recorded_views import _project, _current_text, _rows
        review = job.review
        if not job.requested_by.is_active:
            raise ValueError('The requesting editor is no longer active.')
        _project(review.project_id, job.requested_by)
        current = _current_text(review.project)
        if review.revision != job.revision or current is None or [
                (r['page'], r['segment'], r['text_sha256']) for r in _rows(current)] != [
                (r['page'], r['segment'], r['text_sha256']) for r in job.review_data['segments']]:
            raise ValueError('The text or review changed before extraction.')
        def progress(phase, completed, total):
            job.progress = job.progress + [{'phase': phase, 'completed': completed,
                'total': total, 'at': timezone.now().isoformat()}]
            RecordingImport.objects.filter(pk=job.pk, status='running').update(
                progress=job.progress, updated_at=timezone.now())
        output = Path(review.source_file.path).parent / ('import_' + str(job.pk))
        manifest = extract_reviewed_recording(review.text_snapshot, job.review_data,
                                             Path(review.source_file.path), output, progress=progress)
        with transaction.atomic():
            latest = RecordingReview.objects.select_for_update().get(pk=review.pk)
            current = _current_text(review.project)
            if latest.revision != job.revision or current is None or [
                    (r['page'], r['segment'], r['text_sha256']) for r in _rows(current)] != [
                    (r['page'], r['segment'], r['text_sha256']) for r in job.review_data['segments']]:
                raise ValueError('The text or review changed during extraction.')
            RecordingImport.objects.filter(pk=job.pk, status='running').update(
                status='ready', manifest=manifest, output_directory=str(output), error='',
                updated_at=timezone.now())
    except Exception:
        # Keep source/history and any extracted output for diagnosis; do not retry
        # an uncertain result automatically or expose tool diagnostics to users.
        RecordingImport.objects.filter(pk=job.pk, status='running').update(
            status='failed', error='Extraction did not finish. Check the source, timings and current text before creating a revised review.',
            updated_at=timezone.now())

