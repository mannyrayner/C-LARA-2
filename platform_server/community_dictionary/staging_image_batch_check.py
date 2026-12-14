"""Exercise the installed batch workflow from the fixed synthetic staging fixture."""
from decimal import Decimal
import io
import uuid

from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import RequestFactory
from PIL import Image

from projects.models import Profile
from . import image_batch_views as views, image_batches as batches
from .models import Contribution, Dictionary, Entry, ImageStudy
from .staging_review_fixture import require
from .storage import delete_file, write_upload


def check():
    """Use a simulated provider and roll back every synthetic database write."""
    paths = []
    try:
        with transaction.atomic():
            owner = get_user_model().objects.create_user('staging-batch-check-' + uuid.uuid4().hex)
            Profile.objects.update_or_create(user=owner, defaults={'use_personal_openai_key': True,
                'openai_api_key': 'synthetic-staging-check'})
            dictionary = Dictionary.objects.create(owner=owner, name='Synthetic batch smoke check',
                language='English', image_generation_enabled=True)
            first = Entry.objects.create(dictionary=dictionary, created_by=owner, word='The red boat.')
            second = Entry.objects.create(dictionary=dictionary, created_by=owner, word='The blue umbrella.')
            hidden = Entry.objects.create(dictionary=dictionary, created_by=owner, archived=True)
            data = io.BytesIO()
            Image.new('RGB', (40, 40), '#903e48').save(data, 'JPEG')
            prepared = (data.getvalue(), 'image/jpeg', '.jpg')
            style = Contribution.objects.create(entry=hidden, author=owner, kind='image', status='accepted',
                body='Synthetic fixture style', provenance={'role': 'dictionary_style'},
                **write_upload(prepared, dictionary.pk, paths))
            original = Contribution.objects.create(entry=first, author=owner, kind='image', status='accepted',
                **write_upload(prepared, dictionary.pk, paths))
            first.selected_image = original
            first.save(update_fields=['selected_image'])
            dictionary.image_style = style
            dictionary.save(update_fields=['image_style'])
            _, _, _, estimate = batches.images.configuration(owner)
            factory = RequestFactory()
            request = factory.post('/', {'submission_id': str(uuid.uuid4()), 'style_id': style.pk,
                'policy_revision': dictionary.image_generation_revision, 'image_consent': 'on',
                'instructions': f'{first.pk} | A red boat\n{second.pk} | A blue umbrella',
                'ceiling': estimate * 2})
            request.user = owner
            response = views.start(request, dictionary.pk)
            first_receipt = ImageStudy.objects.filter(dictionary=dictionary, entry=first).first()
            require(response.status_code == 302 and first_receipt)
            batch = uuid.UUID(batches.metadata(first_receipt)['id'])
            receipts = batches.studies(dictionary, owner, batch)
            require(receipts.count() == 2)

            calls = []

            def generate(study, key):
                calls.append(study.pk)
                return prepared, {'completion_tokens': 1000}, ''

            # The outer rollback drops the asynchronous callbacks. Run the same
            # dispatcher here with the fixed synthetic image instead.
            for action in ('pause', 'resume'):
                request = factory.post('/', {'action': action})
                request.user = owner
                require(views.action(request, dictionary.pk, batch).status_code == 302)
                batches.run(batch, generate=generate)
                if action == 'pause':
                    require(not calls)
            paths.extend(ImageStudy.objects.filter(dictionary=dictionary).exclude(file_path='').values_list('file_path', flat=True))
            request = factory.post('/', {'action': 'cancel'})
            request.user = owner
            require(views.action(request, dictionary.pk, batch).status_code == 302)
            batches.run(batch, generate=generate)
            items = sorted(receipts, key=lambda row: batches.metadata(row)['position'])
            first.refresh_from_db()
            require(len(calls) == 1 and [batches.status(item) for item in items] == ['ready', 'cancelled']
                    and items[0].cost_usd == Decimal('0.030000') and first.selected_image_id == original.pk
                    and first.contributions.count() == 1)
            request = factory.get('/')
            request.user = owner
            response = views.detail(request, dictionary.pk, batch)
            require(response.status_code == 200 and b'Review preview' in response.content)
            # Exercise the new diagnostic using a fixed failure, never a provider.
            model, _, personal, estimate = batches.images.configuration(owner)
            failure_batch = batches.create(dictionary, owner, style, {first.pk: first},
                {first.pk: 'Synthetic failed request'}, model=model, personal=personal,
                estimate=estimate, ceiling=estimate, extra=False)

            def synthetic_failure(study, key):
                raise RuntimeError('synthetic-private-detail')

            try:
                batches.run(failure_batch, generate=synthetic_failure)
            except RuntimeError:
                pass
            else:
                require(False)
            failed = batches.studies(dictionary, owner, failure_batch).get()
            diagnostic = batches.metadata(failed)['worker_failure']
            require(diagnostic['phase'] == 'provider_call'
                    and diagnostic['category'] == 'RuntimeError' and not failed.accounted)
            response = views.detail(request, dictionary.pk, failure_batch)
            require(response.status_code == 200 and b'Recorded worker failure' in response.content
                    and b'synthetic-private-detail' not in response.content)
            transaction.set_rollback(True)
    finally:
        for path in paths:
            delete_file(path)
