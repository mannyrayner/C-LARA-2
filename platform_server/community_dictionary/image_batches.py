"""Generate private entry-picture previews one paid receipt at a time."""
from datetime import timedelta
from decimal import Decimal
import logging

from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from . import image_capacity, image_generation as images
from .models import Dictionary, ImageBatch, ImageBatchItem, ImageStudy
from .permissions import is_editor, is_owner
from .services import Conflict, event
from .storage import delete_file, write_upload

logger = logging.getLogger(__name__)
BatchStatus = ImageBatch.Status
ItemStatus = ImageBatchItem.Status
PREVIEW_DAYS = 30
ORPHAN_AFTER = timedelta(seconds=images.TIMEOUT + 120)


def snapshot(entry):
    return [entry.text_version, entry.meaning_version, entry.category_version,
            entry.current_text_id, entry.selected_image_id]


def current(item):
    entry = item.entry
    return bool(entry and not entry.archived and entry.word == item.entry_label and snapshot(entry) == item.snapshot)


def cost_summary(batch, items):
    actual = sum((item.cost_usd for item in items if item.cost_usd is not None), Decimal('0'))
    unknown = sum(item.started_at is not None and item.cost_usd is None for item in items)
    return actual, batch.estimate_usd * unknown, unknown


def item_status(item):
    if item.status == ItemStatus.GENERATING and item.started_at < timezone.now() - ORPHAN_AFTER:
        return ItemStatus.INTERRUPTED
    return item.status


def interrupt_expired(batch):
    # The provider may have received the request. Keep its full reservation.
    batch.items.filter(status=ItemStatus.GENERATING,
        started_at__lt=timezone.now() - ORPHAN_AFTER).update(status=ItemStatus.INTERRUPTED)


def queue(batch_id, *, workers=None):
    from django_q.tasks import async_task
    waiting = ImageBatchItem.objects.filter(batch_id=batch_id, batch__status=BatchStatus.QUEUED,
        status=ItemStatus.WAITING).count()
    for _ in range(min(waiting, image_capacity.limit() if workers is None else workers)):
        try:
            async_task('community_dictionary.image_batches.run', str(batch_id),
                q_options={'task_name': f'entry-pictures-{batch_id}', 'timeout': 420, 'ack_failure': True})
        except Exception:
            logger.warning('Could not queue image batch %s; it can be resumed', batch_id)
            break


def queue_next(user_id):
    ids = ImageBatch.objects.filter(user_id=user_id, status=BatchStatus.QUEUED,
        items__status=ItemStatus.WAITING).order_by('created_at').values_list('pk', flat=True)
    batch_id = ids.first()
    if batch_id and image_capacity.active(user_id).count() < image_capacity.limit():
        queue(batch_id, workers=1)


def pause(batch, reason):
    batch.status = BatchStatus.PAUSED
    batch.pause_reason = reason
    batch.save(update_fields=['status', 'pause_reason'])


def approved_configuration(batch, dictionary):
    from .image_views import participation_revision

    user = batch.user
    style = images.active_style(dictionary)
    if (not user.is_active or not is_editor(user, dictionary) or not dictionary.image_generation_enabled
            or not style or style.pk != batch.style_id_at_approval or style.body != batch.style_description
            or dictionary.image_generation_revision != batch.policy_revision
            or dictionary.membership_revision != batch.membership_revision
            or participation_revision(user, dictionary) != batch.participation_revision):
        raise Conflict('The approved style, settings or permissions changed. Create a fresh batch.')
    model, key, personal, estimate = images.configuration(user)
    if (model, personal, estimate) != (batch.model, batch.personal_key, batch.estimate_usd):
        raise Conflict('The image model or payment settings changed. Create a fresh batch.')
    return style, key


@transaction.atomic
def claim(batch_id):
    dictionary_id = ImageBatch.objects.filter(pk=batch_id).values_list('dictionary_id', flat=True).first()
    dictionary = Dictionary.objects.select_for_update().filter(pk=dictionary_id).first()
    if dictionary is None:
        return None
    batch = ImageBatch.objects.select_for_update().select_related('user').filter(pk=batch_id,
        status=BatchStatus.QUEUED).first()
    if batch is None:
        return None
    interrupt_expired(batch)
    items = list(batch.items.select_related('entry'))
    waiting = [item for item in items if item.status == ItemStatus.WAITING]
    if not waiting:
        return None
    try:
        style, key = approved_configuration(batch, dictionary)
        for item in waiting:
            if current(item):
                break
            item.status = ItemStatus.STALE
            item.save(update_fields=['status'])
        else:
            return None
        actual, held, _ = cost_summary(batch, items)
        if actual + held + batch.estimate_usd > batch.ceiling_usd:
            raise Conflict('The approved spending ceiling leaves too little for another attempt.')
        get_user_model().objects.select_for_update().get(pk=batch.user_id)
        images.approve_capacity(dictionary, batch.user, batch.extra_allowance)
        slot = image_capacity.reserve(batch.user, batch.estimate_usd,
            personal=batch.personal_key, group=f'batch:{batch.pk}')
    except image_capacity.Busy:
        # A finishing picture wakes queued work for this payer.
        return None
    except (Conflict, Http404) as exc:
        pause(batch, str(exc)[:160] or 'The requester no longer has access.')
        return None
    now = timezone.now()
    study = ImageStudy.objects.create(dictionary=dictionary, entry=item.entry, user=batch.user,
        kind='entry', created_at=now, expires_at=now + timedelta(days=PREVIEW_DAYS),
        subject=item.instruction, style_description=batch.style_description, source_style=style,
        style_baseline_id=style.pk, policy_revision=batch.policy_revision,
        membership_revision=batch.membership_revision, participation_revision=batch.participation_revision,
        model=batch.model, quality=images.QUALITY, personal_key=batch.personal_key,
        prompt=images.prompt_for(item.instruction, batch.style_description),
        usage={image_capacity.KEY: slot, **({'owner_allowance': {'approved_by': batch.user_id,
            'approved_at': batch.created_at.isoformat()}} if batch.extra_allowance else {})})
    item.study, item.status, item.started_at = study, ItemStatus.GENERATING, now
    item.save(update_fields=['study', 'status', 'started_at'])
    event(dictionary, batch.user, 'image_generation', item.entry, f'Batch {batch.pk}; attempt {study.pk}')
    return item.pk, study, key


def run(batch_id, *, generate=None):
    claimed = claim(batch_id)
    if claimed is None:
        return
    item_id, study, key = claimed
    paths = []
    try:
        prepared, usage, failure = (generate or images.generate)(study, key)
        with transaction.atomic():
            dictionary = Dictionary.objects.select_for_update().get(pk=study.dictionary_id)
            receipt = ImageStudy.objects.select_for_update().select_related('user').get(pk=study.pk)
            item = ImageBatchItem.objects.select_related('entry').get(pk=item_id)
            images.account(receipt, usage)
            receipt.failure_code = failure
            from .image_views import can_save
            if receipt.status != 'processing' or not can_save(receipt, dictionary, batch_item=item):
                item.status = ItemStatus.STALE
                receipt.status = 'discarded'
                receipt.subject = receipt.style_description = receipt.prompt = ''
            elif prepared:
                for field, value in write_upload(prepared, dictionary.pk, paths).items():
                    setattr(receipt, field, value)
                item.status = ItemStatus.READY
                item.generated_at = timezone.now()
                receipt.status = 'ready'
            else:
                item.status, receipt.status = ItemStatus.FAILED, 'failed'
            item.cost_usd = receipt.cost_usd
            item.save(update_fields=['status', 'generated_at', 'cost_usd'])
            receipt.save()
    except Exception:
        for path in paths:
            delete_file(path)
        raise
    finally:
        image_capacity.wake(study.user_id)
