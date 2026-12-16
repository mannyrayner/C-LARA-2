"""Copy a reviewed clip to a dictionary draft; accepting it remains separate."""
from pathlib import Path

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from pipeline.recorded_audio import _clip, text_digest
from community_dictionary.models import Dictionary, Entry, Contribution
from community_dictionary.permissions import get_dictionary, require_editor
from community_dictionary.services import Conflict, event
from community_dictionary.storage import write_upload, delete_file
from .models import Project, RecordingImport, RecordingReview
from .recorded_views import _project, _current_text


class AttachmentForm(forms.Form):
    dictionary_id = forms.IntegerField(min_value=1)
    entry_id = forms.IntegerField(min_value=1)
    clip_index = forms.IntegerField(min_value=0, label='Clip number (first clip is 0)')


def _target(user, dictionary_id, entry_id):
    dictionary = get_dictionary(user, dictionary_id)
    require_editor(user, dictionary)
    entry = get_object_or_404(Entry, pk=entry_id, dictionary=dictionary, archived=False)
    if not entry.current_text_id or not entry.word.strip():
        raise Conflict('Accept the target entry wording first.')
    return dictionary, entry


def _current_clip(project, job, index, entry):
    from .recorded_selection import recording_pipeline_options
    if job.review.project_id != project.pk or job.status != 'ready' or not job.review.permission_confirmed:
        raise Conflict('Choose a current ready recording import with reuse permission.')
    # Validate the complete frozen review, current source wording, and clip hashes.
    project.recorded_import = job
    recording_pipeline_options(project, _current_text(project))
    from community_dictionary.tts import language_code
    source_language = language_code(project.language) or project.language.strip().casefold()
    target_language = language_code(entry.dictionary.language) or entry.dictionary.language.strip().casefold()
    if source_language != target_language:
        raise Conflict('The recording and dictionary languages do not match.')
    rows = job.manifest['segments']
    if index < 0 or index >= len(rows):
        raise Conflict('Choose a clip from this import.')
    row = rows[index]
    if row['text_sha256'] != text_digest(entry.word):
        raise Conflict('The clip words do not match the accepted entry wording.')
    expected = Path(job.review.source_file.path).parent / ('import_' + str(job.pk))
    return row, _clip(expected.resolve(), row['file'], row['sha256'])


def attach(user, project_id, import_id, index, dictionary_id, entry_id, version, wording_id):
    paths = []
    try:
        with transaction.atomic():
            project = _project(project_id, user)
            project = Project.objects.select_for_update().get(pk=project.pk)
            job = get_object_or_404(RecordingImport.objects.select_related('review'), pk=import_id,
                                    review__project=project)
            RecordingReview.objects.select_for_update().get(pk=job.review_id)
            dictionary, entry = _target(user, dictionary_id, entry_id)
            Dictionary.objects.select_for_update().get(pk=dictionary.pk)
            entry = Entry.objects.select_for_update().get(pk=entry.pk)
            if entry.text_version != version or entry.current_text_id != wording_id:
                raise Conflict('The entry wording changed after preview. Preview again.')
            row, path = _current_clip(project, job, index, entry)
            existing = Contribution.objects.filter(entry=entry, kind='audio',
                status__in=['pending', 'accepted'], provenance__recorded_import=str(job.pk),
                provenance__clip_index=index, shared_from_id=wording_id).first()
            if existing:
                return existing
            if path.stat().st_size > 15 * 1024 * 1024:
                raise Conflict('This clip exceeds the dictionary upload limit of 15 MB.')
            media = write_upload((path.read_bytes(), 'audio/wav', '.wav'), dictionary.pk, paths)
            credit = f"Read by {job.manifest['reader']}. Source: {job.manifest['source']}"
            contribution = Contribution.objects.create(entry=entry, author=user, kind='audio',
                label=f"Read by {job.manifest['reader']}"[:200], body=credit[:3000],
                base_version=entry.text_version, shared_from_id=wording_id,
                provenance={'origin': 'reviewed_recording', 'permission_confirmed': True,
                    'recorded_import': str(job.pk), 'clip_index': index,
                    'source_sha256': job.manifest['source_sha256'], 'clip_sha256': row['sha256'],
                    'text_sha256': row['text_sha256'], 'reader': job.manifest['reader'],
                    'source': job.manifest['source']}, **media)
            event(dictionary, user, 'contribute', entry, f'Reviewed recording draft {contribution.pk}; reuse permission confirmed')
            return contribution
    except Exception:
        for path in paths:
            delete_file(path)
        raise


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def attachment(request, pk, import_id):
    project = _project(pk, request.user)
    job = get_object_or_404(RecordingImport.objects.select_related('review'), pk=import_id,
                            review__project=project, status='ready')
    form = AttachmentForm(request.POST or None)
    preview, saved, error = None, None, ''
    if request.method == 'POST' and form.is_valid():
        values = form.cleaned_data
        try:
            dictionary, entry = _target(request.user, values['dictionary_id'], values['entry_id'])
            _current_clip(project, job, values['clip_index'], entry)
            if request.POST.get('action') == 'attach':
                if request.POST.get('permission_confirmed') != 'on':
                    raise Conflict('Confirm permission to reuse this clip in the target dictionary.')
                saved = attach(request.user, pk, import_id, values['clip_index'], dictionary.pk,
                    entry.pk, int(request.POST.get('entry_version', '-1')),
                    int(request.POST.get('wording_id', '-1')))
            else:
                preview = entry
        except (Conflict, ValueError, OSError, KeyError) as exc:
            error = str(exc) if isinstance(exc, Conflict) else 'The reviewed recording is no longer current. Check the source, wording and clips.'
    return render(request, 'projects/recording_attachment.html', {
        'project': project, 'job': job, 'form': form, 'preview': preview, 'saved': saved, 'error': error})
