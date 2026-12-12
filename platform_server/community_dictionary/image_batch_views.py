"""Create and monitor private batches of entry-picture previews."""
from collections import Counter
from decimal import Decimal
from uuid import UUID

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from . import image_batches as batches, image_generation as images
from .image_views import participation_revision
from .models import Dictionary, Event, ImageBatch, ImageBatchItem
from .permissions import get_dictionary, is_owner, require_editor
from .services import Conflict, event, submit_once
from .views import context, fail

MAX_ENTRIES = 100
RETRYABLE = {batches.ItemStatus.FAILED, batches.ItemStatus.INTERRUPTED, batches.ItemStatus.STALE}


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


def batch_url(batch):
    return reverse('community_dictionary:image-batch', args=[batch.dictionary_id, batch.pk])


def get_batch(user, dictionary, batch_id, lock=False):
    query = ImageBatch.objects.select_for_update() if lock else ImageBatch.objects
    return get_object_or_404(query, pk=batch_id, dictionary=dictionary, user=user)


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
        retry = get_batch(request.user, dictionary, retry_id)
        items = retry.items.exclude(entry__isnull=True).filter(entry__archived=False)
        initial['instructions'] = '\n'.join(f'{item.entry_id} | {item.instruction}' for item in items
            if batches.item_status(item) in RETRYABLE)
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
            batch = ImageBatch.objects.create(dictionary=current, user=request.user, model=model,
                personal_key=personal, ceiling_usd=data['ceiling'], estimate_usd=estimate,
                style_id_at_approval=active_style.pk, style_description=active_style.body,
                policy_revision=current.image_generation_revision, membership_revision=current.membership_revision,
                participation_revision=participation_revision(request.user, current), extra_allowance=extra)
            ImageBatchItem.objects.bulk_create([
                ImageBatchItem(batch=batch, entry=targets[entry_id], entry_label=targets[entry_id].word,
                    snapshot=batches.snapshot(targets[entry_id]), instruction=instruction)
                for entry_id, instruction in subjects.items()
            ])
            event(current, request.user, 'image_batch', detail=f'OpenAI consent; batch {batch.pk}; items {len(subjects)}')
            transaction.on_commit(lambda: batches.queue(batch.pk), robust=True)
            return batch_url(batch)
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
        previous=dictionary.image_batches.filter(user=request.user).order_by('-created_at')[:20],
        submission_id=request.POST.get('submission_id') or context(request)['submission_id']))


@login_required
def detail(request, pk, batch_id):
    dictionary = get_dictionary(request.user, pk)
    require_editor(request.user, dictionary)
    batch = get_batch(request.user, dictionary, batch_id)
    items = list(batch.items.select_related('entry__selected_image', 'study__saved_contribution'))
    now = timezone.now()
    counts = Counter()
    for item in items:
        state = batches.item_status(item)
        counts[state] += 1
        item.display_status = batches.ItemStatus(state).label
        item.preview = item.study and item.study.status == 'ready' and item.study.expires_at > now
        item.selected = (item.study and item.study.saved_contribution_id and item.entry
                         and item.entry.selected_image_id == item.study.saved_contribution_id)
    selected = {f'Contribution {item.study.saved_contribution_id}': item for item in items if item.selected}
    if selected:
        for action, contribution, when in Event.objects.filter(dictionary=dictionary,
                action__in=['accept', 'select_image'], detail__in=selected).order_by(
                'created_at').values_list('action', 'detail', 'created_at'):
            item = selected[contribution]
            if action == 'select_image' or not getattr(item, 'selected_at', None):
                item.selected_at = when
    actual, reserved, unknown = batches.cost_summary(batch, items)
    return render(request, 'community_dictionary/image_batch.html', context(request, dictionary,
        batch=batch, items=items, counts=counts, actual=actual, reserved=reserved, unknown=unknown,
        waiting=counts[batches.ItemStatus.WAITING], running=counts[batches.ItemStatus.GENERATING],
        retryable=any(counts[state] for state in RETRYABLE),
        total=len(items), completed=not (counts[batches.ItemStatus.WAITING] or counts[batches.ItemStatus.GENERATING])))


@login_required
@require_POST
def action(request, pk, batch_id):
    with transaction.atomic():
        Dictionary.objects.select_for_update().filter(pk=pk).first()
        dictionary = get_dictionary(request.user, pk)
        require_editor(request.user, dictionary)
        batch = get_batch(request.user, dictionary, batch_id, lock=True)
        batches.interrupt_expired(batch)
        waiting = batch.items.filter(status=batches.ItemStatus.WAITING)
        operation = request.POST.get('action')
        if operation not in {'resume', 'pause', 'cancel'}:
            return fail(request, 'Choose a batch action.', 400)
        if not waiting.exists():
            return redirect(batch_url(batch))
        if operation == 'pause':
            batches.pause(batch, '')
        elif operation == 'cancel':
            waiting.update(status=batches.ItemStatus.CANCELLED)
            batch.status, batch.pause_reason = batches.BatchStatus.CANCELLED, ''
            batch.save(update_fields=['status', 'pause_reason'])
        else:
            batch.status, batch.pause_reason = batches.BatchStatus.QUEUED, ''
            batch.save(update_fields=['status', 'pause_reason'])
            transaction.on_commit(lambda: batches.queue(batch.pk), robust=True)
    return redirect(batch_url(batch))
