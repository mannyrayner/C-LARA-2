"""The private preview receipts are also the durable batch queue."""
from datetime import timedelta
from decimal import Decimal
import hashlib
import json
import logging
import uuid

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from . import image_capacity, image_generation as images
from .models import Dictionary, ImageStudy
from .services import Conflict, event
from .storage import delete_file, write_upload

logger = logging.getLogger(__name__)
KEY = images.BATCH_KEY
PREVIEW_DAYS = 30
ORPHAN_AFTER = timedelta(seconds=images.TIMEOUT + 120)
LABELS = {'queued': 'Queued', 'generating': 'Generating', 'ready': 'Generated',
          'failed': 'Failed', 'interrupted': 'Result unknown', 'stale': 'Entry changed',
          'cancelled': 'Cancelled'}


def metadata(study):
    return study.usage[KEY]


def studies(dictionary, user, batch_id):
    return ImageStudy.objects.filter(dictionary=dictionary, user=user, usage__image_batch__id=str(batch_id))


def waiting(query):
    return query.filter(status='processing', usage__image_batch__state='queued')


def snapshot(entry):
    values = [entry.word, entry.text_version, entry.meaning_version, entry.category_version,
              entry.current_text_id, entry.selected_image_id]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def current(study):
    entry = study.entry
    return bool(entry and not entry.archived and snapshot(entry) == metadata(study)['snapshot'])


def create(dictionary, user, style, targets, subjects, *, model, personal, estimate, ceiling, extra, pilot_size=0):
    from .image_views import participation_revision

    batch_id = uuid.uuid4()
    now = timezone.now()
    approval = {'id': str(batch_id), 'state': 'queued', 'approved_at': now.isoformat(),
                'estimate': str(estimate), 'ceiling': str(ceiling), 'extra': extra,
                'pilot_size': pilot_size}
    revision = participation_revision(user, dictionary)
    ImageStudy.objects.bulk_create([
        ImageStudy(dictionary=dictionary, entry=targets[entry_id], user=user, kind='entry',
            created_at=now, expires_at=now + timedelta(days=PREVIEW_DAYS), subject=instruction,
            style_description=style.body, source_style=style, style_baseline_id=style.pk,
            policy_revision=dictionary.image_generation_revision, membership_revision=dictionary.membership_revision,
            participation_revision=revision, model=model, quality=images.QUALITY, personal_key=personal,
            prompt=images.prompt_for(instruction, style.body),
            usage={KEY: {**approval, 'position': position, 'snapshot': snapshot(targets[entry_id]),
                'baseline_image_id': targets[entry_id].selected_image_id,
                **({'pilot_hold': True, 'paused': 'Review the pilot before releasing further requests.'}
                   if pilot_size and position >= pilot_size else {})}})
        for position, (entry_id, instruction) in enumerate(subjects.items())
    ])
    event(dictionary, user, 'image_batch', detail=f'OpenAI consent; batch {batch_id}; items {len(subjects)}')
    return batch_id


def status(study):
    data = metadata(study)
    state = data['state']
    if state == 'generating' and study.created_at < timezone.now() - ORPHAN_AFTER:
        return 'interrupted'
    if state == 'queued':
        if study.expires_at <= timezone.now():
            return 'cancelled'
        if study.status == 'discarded':
            return 'stale'
    return state


def costs(rows):
    actual = sum((row.cost_usd for row in rows if row.cost_usd is not None), Decimal('0'))
    pending = [row for row in rows if metadata(row).get('started') and row.cost_usd is None]
    return actual, sum((Decimal(metadata(row)['estimate']) for row in pending), Decimal('0')), len(pending)


def queue(batch_id, *, workers=None):
    from django_q.tasks import async_task
    query = waiting(ImageStudy.objects.filter(usage__image_batch__id=str(batch_id),
        usage__image_batch__paused__isnull=True, expires_at__gt=timezone.now()))
    count = query.count()
    for _ in range(min(count, image_capacity.limit() if workers is None else workers)):
        try:
            async_task('community_dictionary.image_batches.run', str(batch_id),
                q_options={'task_name': f'entry-pictures-{batch_id}', 'timeout': 420, 'ack_failure': True})
        except Exception:
            logger.warning('Could not queue image batch %s; it can be resumed', batch_id)
            break


def queue_next(user_id):
    row = waiting(ImageStudy.objects.filter(user_id=user_id, usage__image_batch__paused__isnull=True,
        expires_at__gt=timezone.now())).order_by('created_at').first()
    if row and image_capacity.active(user_id).count() < image_capacity.limit():
        queue(metadata(row)['id'], workers=1)


def update_waiting(rows, action, reason=''):
    for row in rows:
        data = metadata(row)
        if action == 'pause':
            data['paused'] = reason
        elif action == 'resume':
            if not data.get('pilot_hold'):
                data.pop('paused', None)
        else:
            data['state'] = 'cancelled'
            row.status = 'discarded'
        row.save(update_fields=['status', 'usage'])


def check_configuration(study, dictionary):
    from .image_views import can_save

    if not can_save(study, dictionary):
        raise Conflict('The approved style, settings or permissions changed. Create a fresh batch.')
    active = images.active_style(dictionary)
    if not active or active.pk != study.style_baseline_id or active.body != study.style_description:
        raise Conflict('The approved style changed. Create a fresh batch.')
    model, key, personal, estimate = images.configuration(study.user)
    if (model, personal, estimate) != (study.model, study.personal_key, Decimal(metadata(study)['estimate'])):
        raise Conflict('The image model or payment settings changed. Create a fresh batch.')
    return key, estimate


@transaction.atomic
def claim(batch_id):
    group = ImageStudy.objects.filter(usage__image_batch__id=str(batch_id))
    dictionary_id = group.values_list('dictionary_id', flat=True).first()
    dictionary = Dictionary.objects.select_for_update().filter(pk=dictionary_id).first()
    if dictionary is None:
        return None
    rows = list(group.filter(dictionary=dictionary).select_related('entry', 'user')
                .select_for_update(of=('self',)).order_by('pk'))
    queued = sorted((row for row in rows if row.status == 'processing' and status(row) == 'queued'
        and 'paused' not in metadata(row) and row.expires_at > timezone.now()),
        key=lambda row: metadata(row)['position'])
    for study in queued:
        if current(study):
            break
        metadata(study)['state'] = 'stale'
        study.status = 'discarded'
        study.save(update_fields=['status', 'usage'])
    else:
        return None
    data = metadata(study)
    try:
        key, estimate = check_configuration(study, dictionary)
        actual, held, _ = costs(rows)
        if actual + held + estimate > Decimal(data['ceiling']):
            if any(status(row) == 'generating' for row in rows):
                return None
            raise Conflict('The approved spending ceiling leaves too little for another attempt.')
        get_user_model().objects.select_for_update().get(pk=study.user_id)
        images.approve_capacity(dictionary, study.user, data['extra'])
        slot = image_capacity.reserve(study.user, estimate, personal=study.personal_key, group=f'batch:{batch_id}')
    except image_capacity.Busy:
        return None
    except Conflict as exc:
        update_waiting([row for row in queued if row.status == 'processing'], 'pause', str(exc))
        return None
    now = timezone.now()
    data.update(state='generating', started=True)
    study.usage[image_capacity.KEY] = slot
    if data['extra']:
        study.usage['owner_allowance'] = {'approved_by': study.user_id, 'approved_at': data['approved_at']}
    study.created_at, study.expires_at = now, now + timedelta(days=PREVIEW_DAYS)
    study.save(update_fields=['created_at', 'expires_at', 'usage'])
    event(dictionary, study.user, 'image_generation', study.entry, f'Batch {batch_id}; attempt {study.pk}')
    return study, key



# Only stable exception categories are shown, never exception messages/tracebacks.
SAFE_FAILURES = {'RuntimeError', 'ValueError', 'TypeError', 'KeyError', 'TimeoutError',
    'OperationalError', 'IntegrityError', 'DataError', 'InterfaceError', 'DatabaseError',
    'ConnectionError', 'ReadTimeout', 'ConnectTimeout', 'APITimeoutError', 'APIConnectionError'}


def record_worker_failure(study_id, phase, error, usage):
    """Best-effort receipt after rollback; no re-accounting or provider replay."""
    try:
        with transaction.atomic():
            row = ImageStudy.objects.select_for_update().get(pk=study_id)
            data = metadata(row)
            data['worker_failure'] = {'phase': phase,
                'category': type(error).__name__ if type(error).__name__ in SAFE_FAILURES else 'Unclassified worker failure',
                'at': timezone.now().isoformat(),
                'returned_usage': {k: v for k, v in usage.items()
                    if k in {'prompt_tokens', 'completion_tokens', 'total_tokens'}
                    and type(v) is int and 0 <= v <= 1000000000}}
            row.save(update_fields=['usage'])
    except Exception:
        logger.warning('Could not retain safe failure diagnostic for image study %s', study_id)


def run(batch_id, *, generate=None):
    claimed = claim(batch_id)
    if claimed is None:
        return
    study, key = claimed
    paths, usage = [], {}
    phase = 'provider_call'
    try:
        prepared, usage, failure = (generate or images.generate)(study, key)
        with transaction.atomic():
            dictionary = Dictionary.objects.select_for_update().get(pk=study.dictionary_id)
            receipt = ImageStudy.objects.select_for_update().select_related('user').get(pk=study.pk)
            phase = 'accounting'
            images.account(receipt, usage)
            data = metadata(receipt)
            receipt.failure_code = failure
            phase = 'source_validation'
            from .image_views import can_save
            if receipt.status != 'processing' or not can_save(receipt, dictionary):
                data['state'] = 'stale'
                receipt.status = 'discarded'
                receipt.subject = receipt.style_description = receipt.prompt = ''
            elif prepared:
                phase = 'media_write'
                for field, value in write_upload(prepared, dictionary.pk, paths).items():
                    setattr(receipt, field, value)
                data.update(state='ready', generated_at=timezone.now().isoformat())
                receipt.status = 'ready'
            else:
                data['state'], receipt.status = 'failed', 'failed'
            phase = 'receipt_save'
            receipt.save()
    except Exception as exc:
        record_worker_failure(study.pk, phase, exc, usage)
        for path in paths:
            delete_file(path)
        raise
    finally:
        image_capacity.wake(study.user_id)
