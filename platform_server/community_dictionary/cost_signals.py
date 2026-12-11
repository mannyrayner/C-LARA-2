"""Record billing observations while their original resource binding exists."""
from django.core.exceptions import ValidationError
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver

from projects.models import AIUsageCharge
from . import cost_records, models


@receiver(post_save, sender=models.Dictionary, dispatch_uid='dictionary_cost_coverage_v1')
def dictionary_created(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        cost_records.start_dictionary(instance)


def receipt_changed(sender, instance, raw=False, origin=None, **kwargs):
    if raw or isinstance(origin, models.Dictionary) or getattr(origin, 'model', None) is models.Dictionary:
        return
    # Use the stored DecimalField precision, not an unrounded in-memory value
    # left on the instance after save. Charge mirrors use that same precision.
    current = sender.objects.filter(pk=instance.pk).first()
    if current is not None:
        cost_records.observe(current)


for model in (models.AudioStudy, models.PhotoStudy, models.ImageStudy, models.PictureCapture,
              models.CaptureSpeech, models.PortItem, models.PortSpeech):
    post_save.connect(receipt_changed, sender=model, dispatch_uid='cost_save_' + model.__name__)
    pre_delete.connect(receipt_changed, sender=model, dispatch_uid='cost_delete_' + model.__name__)


@receiver(post_save, sender=AIUsageCharge, dispatch_uid='dictionary_cost_charge_v1')
def charge_recorded(sender, instance, raw=False, **kwargs):
    if raw:
        return
    parts = instance.request_type.split(':', 2)
    if len(parts) < 2:
        return
    candidates = {'tts': (models.AudioStudy,), 'photo': (models.PhotoStudy,),
        'image': (models.ImageStudy,), 'capture': (models.PictureCapture, models.ImageStudy),
        'port': (models.PortItem,)}.get(parts[0], ())
    for model in candidates:
        try:
            row = model.objects.filter(pk=parts[1]).first()
        except (ValueError, TypeError, ValidationError):
            continue
        if row is not None:
            user_id = row.run.port.user_id if isinstance(row, models.PortItem) else row.user_id
            if user_id == instance.user_id:
                cost_records.observe(row)
            return
