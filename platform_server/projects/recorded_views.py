"""Private native recording upload and timing review; no paid operations."""
from pathlib import Path

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.utils import timezone
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from pipeline.recorded_audio import _time, file_digest, text_digest, timings_from_labels
from .models import ProjectCollaborator, RecordingReview, RecordingImport


class SourceForm(forms.Form):
    recording = forms.FileField()
    reader = forms.CharField(max_length=200)
    source_credit = forms.CharField(widget=forms.Textarea, max_length=4000)
    permission_confirmed = forms.BooleanField(label='I have permission to reuse this recording')

    def clean_recording(self):
        value = self.cleaned_data['recording']
        if value.size > 200 * 1024 * 1024:
            raise forms.ValidationError('Please use a recording smaller than 200 MB.')
        if Path(value.name).suffix.lower() not in {'.wav', '.mp3', '.ogg', '.m4a', '.webm', '.flac'}:
            raise forms.ValidationError('Use WAV, MP3, Ogg, M4A, WebM or FLAC audio.')
        return value


def _project(pk, user):
    from .views import _get_project_for_user
    return _get_project_for_user(pk=pk, user=user, min_role=ProjectCollaborator.ROLE_ANNOTATOR)


def _current_text(project):
    from .views import _stage_payload_with_meta
    for stage in ('segmentation_phase_2', 'segmentation_phase_1'):
        result = _stage_payload_with_meta(project, stage)
        if result:
            return result['payload']
    return None


def _rows(text):
    return [{'page': p, 'segment': s, 'text': seg['surface'],
             'text_sha256': text_digest(seg['surface']), 'start': '', 'end': '',
             'words': '', 'join': '', 'approved': False}
            for p, page in enumerate(text.get('pages', []), 1)
            for s, seg in enumerate(page.get('segments', []), 1)
            if seg.get('surface', '').strip()]


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def home(request, pk):
    project = _project(pk, request.user)
    text = _current_text(project)
    form = SourceForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        if not text or not _rows(text):
            form.add_error(None, 'Group the project text into reading segments first.')
        else:
            review = RecordingReview(project=project, created_by=request.user,
                reader=form.cleaned_data['reader'], source_credit=form.cleaned_data['source_credit'],
                permission_confirmed=True, text_snapshot=text, rows=_rows(text))
            try:
                review.source_file.save(form.cleaned_data['recording'].name,
                                        form.cleaned_data['recording'], save=False)
                review.source_sha256 = file_digest(Path(review.source_file.path))
                review.save()
            except Exception:
                if review.source_file.name:
                    review.source_file.delete(save=False)
                raise
            return redirect('recording-review', pk=pk, review_id=review.pk)
    return render(request, 'projects/recording_home.html', {'project': project, 'form': form,
        'reviews': project.recording_reviews.order_by('-created_at')})


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def review(request, pk, review_id):
    project = _project(pk, request.user)
    error, saved = '', False
    with transaction.atomic():
        recording = get_object_or_404(RecordingReview.objects.select_for_update(), project=project, pk=review_id)
        current = _current_text(project)
        stale = current is None or [(r['page'], r['segment'], r['text_sha256']) for r in _rows(current)] != [
            (r['page'], r['segment'], r['text_sha256']) for r in recording.rows]
        if request.method == 'POST':
            if stale:
                error = 'The project text has changed. Start a new recording review for the current text.'
            elif request.POST.get('revision') != str(recording.revision):
                error = 'This review was changed in another window. Reload before saving.'
            else:
                try:
                    if request.POST.get('action') == 'import_proposals':
                        from .recorded_proposals import import_proposals
                        rows = import_proposals(recording.rows,
                            request.POST.get('proposal_json', ''), recording.source_sha256)
                    elif request.POST.get('action') == 'import_labels':
                        labels = request.POST.get('label_text', '')
                        if len(labels) > 1024 * 1024:
                            raise ValueError('Use a label file smaller than 1 MB.')
                        segments = [{'id': f"{r['page']}.{r['segment']}", 'text': r['text']}
                                    for r in recording.rows]
                        proposals = timings_from_labels(segments, labels,
                            duration=request.POST.get('source_duration', ''))['segments']
                        rows = [{**row, 'start': proposal['start'], 'end': proposal['end'],
                                 'timing_source': 'audacity_labels', 'words': '', 'join': '',
                                 'approved': False}
                                for row, proposal in zip(recording.rows, proposals)]
                    else:
                        rows, previous = [], 0.0
                        for i, row in enumerate(recording.rows):
                            start, end = request.POST.get(f'start_{i}', '').strip(), request.POST.get(f'end_{i}', '').strip()
                            if start or end:
                                start, end = _time(start), _time(end)
                                if start >= end or start < previous:
                                    raise ValueError('Use nonempty, ordered intervals without overlaps.')
                                previous = end
                            words = request.POST.get(f'words_{i}', '')
                            join = request.POST.get(f'join_{i}', '')
                            if words not in {'', 'yes', 'no'} or join not in {'', 'good', 'rough', 'bad'}:
                                raise ValueError('Choose the displayed review judgements.')
                            approved = words == 'yes' and join in {'good', 'rough'}
                            if approved and (start == '' or end == ''):
                                raise ValueError('Set both times before approving a passage.')
                            rows.append({**row, 'start': start, 'end': end, 'words': words,
                                         'join': join, 'approved': approved})
                    recording.history = recording.history + [{'revision': recording.revision,
                        'rows': recording.rows, 'changed_by': request.user.pk,
                        'at': timezone.now().isoformat(),
                        'change': {'import_labels': 'audacity_labels', 'import_proposals': 'recognition_proposals'}.get(
                            request.POST.get('action'), 'manual_review')}]
                    recording.rows = rows
                    recording.revision += 1
                    recording.save(update_fields=['rows', 'revision', 'history', 'updated_at'])
                    saved = True
                except ValueError as exc:
                    error = str(exc)
    return render(request, 'projects/recording_review.html', {'project': project,
        'recording': recording, 'error': error, 'saved': saved, 'stale': stale,
        'imports': recording.imports.order_by('-created_at'),
        'can_select': project.owner_id == request.user.pk or project.collaborators.filter(
            user=request.user, role=ProjectCollaborator.ROLE_OWNER).exists()})


@login_required
@never_cache
@require_http_methods(['GET'])
def source(request, pk, review_id):
    project = _project(pk, request.user)
    recording = get_object_or_404(RecordingReview, project=project, pk=review_id)
    try:
        response = FileResponse(recording.source_file.open('rb'))
    except FileNotFoundError:
        raise Http404()
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
@never_cache
@require_http_methods(['POST'])
def extract(request, pk, review_id):
    project = _project(pk, request.user)
    with transaction.atomic():
        recording = get_object_or_404(RecordingReview.objects.select_for_update(), project=project, pk=review_id)
        current = _current_text(project)
        if request.POST.get('revision') != str(recording.revision) or current is None or [
                (r['page'], r['segment'], r['text_sha256']) for r in _rows(current)] != [
                (r['page'], r['segment'], r['text_sha256']) for r in recording.rows]:
            return render(request, 'projects/recording_import_error.html',
                          {'project': project, 'error': 'The text or review changed. Reload and review it before extraction.'}, status=409)
        if not recording.permission_confirmed or not recording.rows or not all(r.get('approved') is True for r in recording.rows):
            return render(request, 'projects/recording_import_error.html',
                          {'project': project, 'error': 'Approve the words and joins for every passage before extraction.'}, status=400)
        data = {'permission_confirmed': True, 'reader': recording.reader,
                'source': recording.source_credit, 'source_sha256': recording.source_sha256,
                'segments': recording.rows}
        job, created = RecordingImport.objects.get_or_create(review=recording,
            revision=recording.revision, defaults={'requested_by': request.user, 'review_data': data})
        if created:
            transaction.on_commit(lambda: _enqueue(job.pk))
    return redirect('recording-review', pk=pk, review_id=review_id)


def _enqueue(import_id):
    from django_q.tasks import async_task
    try:
        async_task('projects.recorded_tasks.extract_recording', str(import_id))
    except Exception:
        # Queue acceptance is uncertain. Preserve one identity and do not requeue
        # it on another click; inspect the existing job before any manual recovery.
        RecordingImport.objects.filter(pk=import_id, status='queued').update(
            error='Queue delivery is uncertain. Check this existing import before retrying.')


@login_required
@never_cache
@require_http_methods(['GET'])
def progress(request, pk, import_id):
    project = _project(pk, request.user)
    job = get_object_or_404(RecordingImport, pk=import_id, review__project=project)
    return JsonResponse({'status': job.status, 'progress': job.progress, 'error': job.error})


@login_required
@never_cache
@require_http_methods(['GET'])
def clip(request, pk, import_id, index):
    from pipeline.recorded_audio import _clip
    project = _project(pk, request.user)
    job = get_object_or_404(RecordingImport.objects.select_related('review'), pk=import_id,
                          review__project=project, status='ready')
    expected = Path(job.review.source_file.path).parent / ('import_' + str(job.pk))
    try:
        if Path(job.output_directory).resolve() != expected.resolve():
            raise ValueError('Invalid import directory')
        row = job.manifest['segments'][index]
        path = _clip(expected.resolve(), row['file'], row['sha256'])
        response = FileResponse(path.open('rb'), content_type='audio/wav')
    except (ValueError, KeyError, IndexError, OSError):
        raise Http404()
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
@never_cache
@require_http_methods(['POST'])
def select(request, pk, import_id):
    from .views import _get_project_for_user
    from .recorded_selection import recording_pipeline_options
    project = _get_project_for_user(pk=pk, user=request.user, min_role=ProjectCollaborator.ROLE_OWNER)
    with transaction.atomic():
        recording_import = get_object_or_404(RecordingImport.objects.select_for_update(),
            pk=import_id, review__project=project, status='ready')
        project.recorded_import = recording_import
        try:
            recording_pipeline_options(project)
        except (ValueError, OSError) as exc:
            return render(request, 'projects/recording_import_error.html',
                          {'project': project, 'error': 'This recording is no longer current. Review the text and clips again.'}, status=409)
        project.audio_mode = project.AUDIO_MODE_RECORDED
        project.save(update_fields=['recorded_import', 'audio_mode', 'updated_at'])
    return redirect('project-annotation-home', pk=pk)
