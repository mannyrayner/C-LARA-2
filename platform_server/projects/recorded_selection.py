"""Resolve only an explicitly selected, current project recording import."""
from pathlib import Path
from pipeline.recorded_audio import attach_recorded_audio
from .models import RecordingImport


def recording_pipeline_options(project, text=None):
    if not project.recorded_import_id:
        raise ValueError('Select a ready human recording before compiling in recorded-audio mode.')
    job = RecordingImport.objects.select_related('review').get(pk=project.recorded_import_id)
    if job.status != 'ready' or job.review.project_id != project.pk or job.review.revision != job.revision:
        raise ValueError('The selected recording is not a current ready import for this project.')
    expected = Path(job.review.source_file.path).parent / ('import_' + str(job.pk))
    if not job.output_directory or Path(job.output_directory).resolve() != expected.resolve():
        raise ValueError('The selected recording directory is invalid.')
    if text is None:
        from .recorded_views import _current_text
        text = _current_text(project)
    if text is None:
        raise ValueError('Current grouped project text is required.')
    attach_recorded_audio(text, job.manifest, expected)
    return {'recorded_audio_manifest': job.manifest, 'recorded_audio_root': expected}
