"""Create and monitor private batches of entry-picture previews."""
from collections import Counter
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from . import image_batches as batches, image_generation as images
from .models import Dictionary, Event, ImageStudy
from .permissions import get_dictionary, is_owner, require_editor
from .services import Conflict, submit_once
from .views import context, fail

MAX_ENTRIES = 100
RETRYABLE = {'failed', 'interrupted', 'stale'}


class BatchForm(forms.Form):
    instructions = forms.CharField(max_length=(2000 + 24) * MAX_ENTRIES,
        label='Entry IDs and picture instructions', widget=forms.Textarea(attrs={'rows': 8}),
        help_text='Enter one line per picture. Put the entry ID first, followed by a vertical bar (|) and the instruction.')
    ceiling = forms.DecimalField(label='Spending ceiling (US dollars)', min_value=Decimal('0.000001'),
        max_digits=12, decimal_places=6)
    style_id = forms.IntegerField(widget=forms.HiddenInput)
    policy_revision = forms.IntegerField(widget=forms.HiddenInput)
    image_consent = forms.BooleanField(label='I have permission to send these instructions and the shared style to OpenAI and pay for the requests.')
    extra_allowance = forms.BooleanField(label='Approve up to one attempt per selected entry above the normal daily picture limit.',
        required=False)

    def clean_instructions(self):
        instructions = {}
        for number, line in enumerate(self.cleaned_data['instructions'].splitlines(), 1):
            if not line.strip():
                continue
            entry, separator, subject = line.partition('|')
            entry, subject = entry.strip(), subject.strip()
            if not separator or not entry.isascii() or not entry.isdecimal() or len(entry) > 18 or not subject:
                raise forms.ValidationError(f'Line {number} needs an entry ID, a vertical bar and an instruction.')
            entry_id = int(entry)
            if entry_id in instructions:
                raise forms.ValidationError(f'Entry {entry_id} appears more than once.')
            if len(subject) > 2000:
                raise forms.ValidationError(f'The instruction on line {number} exceeds 2,000 characters.')
            instructions[entry_id] = subject
        if not 1 <= len(instructions) <= MAX_ENTRIES:
            raise forms.ValidationError(f'Choose between 1 and {MAX_ENTRIES} entries.')
        return instructions


def batch_url(dictionary, batch_id):
    return reverse('community_dictionary:image-batch', args=[dictionary.pk, batch_id])


def previous_batches(dictionary, user):
    approvals = ImageStudy.objects.filter(dictionary=dictionary, user=user, usage__has_key=batches.KEY)
    approvals = approvals.values_list('usage__image_batch__approved_at', 'usage__image_batch__id')
    return [(datetime.fromisoformat(approved_at), batch_id)
            for approved_at, batch_id in approvals.order_by('-usage__image_batch__approved_at').distinct()[:20]]


@login_required
@require_http_methods(['GET', 'POST'])
def start(request, pk):
    dictionary = get_dictionary(request.user, pk)
    require_editor(request.user, dictionary)
    style = images.active_style(dictionary)
    entries = dictionary.entries.filter(archived=False).exclude(word='')
    configured, setup_error = None, ''
    try:
        if not dictionary.image_generation_enabled:
            raise Conflict('Enable AI picture generation in Settings to start a batch.')
        if not style:
            raise Conflict('Approve a shared image style before starting a batch.')
        configured = images.configuration(request.user)
    except Conflict as exc:
        setup_error = str(exc)
    initial = {'style_id': style.pk if style else 0, 'policy_revision': dictionary.image_generation_revision}
    if request.method == 'GET' and request.GET.get('retry'):
        try:
            retry_id = UUID(request.GET['retry'])
        except ValueError as exc:
            raise Http404 from exc
        items = batches.studies(dictionary, request.user, retry_id).filter(entry__archived=False)
        initial['instructions'] = '\n'.join(f'{item.entry_id} | {item.subject}' for item in items
            if batches.status(item) in RETRYABLE and item.subject)
    can_extra = is_owner(request.user, dictionary) and settings.COMMUNITY_DICTIONARY_IMAGE_DAILY_LIMIT > 0
    form = BatchForm(request.POST if request.method == 'POST' else None, initial=initial)
    if not can_extra:
        form.fields.pop('extra_allowance')
    if request.method == 'POST' and not setup_error and form.is_valid():
        def create(paths):
            current = get_dictionary(request.user, pk)  # submit_once holds the dictionary lock.
            require_editor(request.user, current)
            active_style = images.active_style(current)
            data = form.cleaned_data
            if (not current.image_generation_enabled or not active_style or active_style.pk != data['style_id']
                    or current.image_generation_revision != data['policy_revision']):
                raise Conflict('The image settings or style changed. Reload the form before approving the batch.')
            model, _, personal, estimate = images.configuration(request.user)
            extra = data.get('extra_allowance', False)
            counts = images.daily_usage(current, request.user)
            if not counts['limit']:
                raise Conflict('The server administrator has paused AI picture generation.')
            if extra and not is_owner(request.user, current):
                raise Conflict('Only dictionary owners can approve pictures above the normal daily limit.')
            subjects = data['instructions']
            targets = current.entries.filter(archived=False).exclude(word='').in_bulk(subjects)
            if len(targets) != len(subjects):
                raise Conflict('One or more IDs do not belong to an available entry in this dictionary.')
            if data['ceiling'] < estimate * len(subjects):
                raise Conflict(f'The selected pictures require at least US${estimate * len(subjects)} at the current estimate.')
            batch_id = batches.create(current, request.user, active_style, targets, subjects,
                model=model, personal=personal, estimate=estimate, ceiling=data['ceiling'], extra=extra)
            transaction.on_commit(lambda: batches.queue(batch_id), robust=True)
            return batch_url(current, batch_id)
        try:
            return redirect(submit_once(request, dictionary, 'image-batch', create))
        except Conflict as exc:
            form.add_error(None, str(exc))
    search = request.GET.get('q', '').strip()[:255]
    if search:
        entries = entries.filter(word__icontains=search)
    return render(request, 'community_dictionary/image_batches.html', context(request, dictionary,
        form=form, style=style, estimate=configured[3] if configured else None, setup_error=setup_error,
        entry_page=Paginator(entries, 30).get_page(request.GET.get('page')), search=search,
        previous=previous_batches(dictionary, request.user),
        submission_id=request.POST.get('submission_id') or context(request)['submission_id']))


@login_required
def detail(request, pk, batch_id):
    dictionary = get_dictionary(request.user, pk)
    require_editor(request.user, dictionary)
    rows = batches.studies(dictionary, request.user, batch_id).select_related('entry')
    items = sorted(rows, key=lambda row: batches.metadata(row)['position'])
    if not items:
        raise Http404
    approval = batches.metadata(items[0])
    now = timezone.now()
    counts = Counter()
    paused = []
    for item in items:
        item_data = batches.metadata(item)
        state = batches.status(item)
        counts[state] += 1
        if state == 'queued' and 'paused' in item_data:
            paused.append(item_data['paused'])
        item.display_status = batches.LABELS[state]
        item.generated_at = datetime.fromisoformat(item_data['generated_at']) if item_data.get('generated_at') else None
        item.preview = item.status == 'ready' and item.expires_at > now
        item.selected = bool(item.saved_contribution_id and item.entry
                            and item.entry.selected_image_id == item.saved_contribution_id)
    selected = {f'Contribution {item.saved_contribution_id}': item for item in items if item.selected}
    if selected:
        for action, contribution, when in Event.objects.filter(dictionary=dictionary,
                action__in=['accept', 'select_image'], detail__in=selected).order_by(
                'created_at').values_list('action', 'detail', 'created_at'):
            item = selected[contribution]
            if action == 'select_image' or not getattr(item, 'selected_at', None):
                item.selected_at = when
    actual, reserved, unknown = batches.costs(items)
    return render(request, 'community_dictionary/image_batch.html', context(request, dictionary,
        batch_id=batch_id, approved_at=datetime.fromisoformat(approval['approved_at']),
        ceiling=approval['ceiling'], paused=bool(paused), pause_reason=next((reason for reason in paused if reason), ''),
        items=items, counts=counts, actual=actual, reserved=reserved, unknown=unknown,
        waiting=counts['queued'], running=counts['generating'],
        retryable=any(batches.status(item) in RETRYABLE and item.subject for item in items),
        total=len(items), completed=not (counts['queued'] or counts['generating'])))


@login_required
@require_POST
def action(request, pk, batch_id):
    with transaction.atomic():
        Dictionary.objects.select_for_update().filter(pk=pk).first()
        dictionary = get_dictionary(request.user, pk)
        require_editor(request.user, dictionary)
        rows = batches.studies(dictionary, request.user, batch_id)
        if not rows.exists():
            raise Http404
        operation = request.POST.get('action')
        if operation not in {'resume', 'pause', 'cancel'}:
            return fail(request, 'Choose a batch action.', 400)
        batches.update_waiting(batches.waiting(rows), operation)
        if operation == 'resume':
            transaction.on_commit(lambda: batches.queue(batch_id), robust=True)
    return redirect(batch_url(dictionary, batch_id))
