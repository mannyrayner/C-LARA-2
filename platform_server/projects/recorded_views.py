"""Private native recording upload and timing review; no paid operations."""
from pathlib import Path

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.utils import timezone
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from pipeline.recorded_audio import _time, file_digest, text_digest
from .models import ProjectCollaborator, RecordingReview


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
                        'at': timezone.now().isoformat()}]
                    recording.rows = rows
                    recording.revision += 1
                    recording.save(update_fields=['rows', 'revision', 'history', 'updated_at'])
                    saved = True
                except ValueError as exc:
                    error = str(exc)
    return render(request, 'projects/recording_review.html', {'project': project,
        'recording': recording, 'error': error, 'saved': saved, 'stale': stale})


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
