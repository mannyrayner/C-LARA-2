"""Import an existing illustration into the normal page-image version workflow."""
import hashlib
from io import BytesIO
from pathlib import Path
import uuid

from PIL import Image, UnidentifiedImageError
from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import Project, ProjectImagePage, ProjectImagePageVariant
from .recorded_views import _project, _current_text


class ExistingImageForm(forms.Form):
    page = forms.IntegerField(min_value=1)
    illustration = forms.FileField()
    source_credit = forms.CharField(max_length=4000, widget=forms.Textarea)
    permission_confirmed = forms.BooleanField(label='I have permission to reuse this image')
    select_main = forms.BooleanField(required=False, label='Use this version as the page illustration')
    version = forms.CharField(widget=forms.HiddenInput)
    text_hash = forms.CharField(widget=forms.HiddenInput)

    def clean_illustration(self):
        upload = self.cleaned_data['illustration']
        if upload.size > 10 * 1024 * 1024:
            raise forms.ValidationError('Use a JPEG or PNG smaller than 10 MB.')
        raw = upload.read()
        try:
            with Image.open(BytesIO(raw)) as image:
                if image.format not in {'JPEG', 'PNG'} or image.width * image.height > 20_000_000:
                    raise ValueError()
                extension = '.jpg' if image.format == 'JPEG' else '.png'
                image.verify()
            with Image.open(BytesIO(raw)) as image:
                image.load()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            raise forms.ValidationError('Use a valid JPEG or PNG of at most 20 megapixels.')
        return raw, extension


def _pages(project):
    text = _current_text(project) or {}
    return [''.join(str(seg.get('surface', '')) for seg in page.get('segments', []))
            for page in text.get('pages', [])]


def _digest(pages):
    import json
    return hashlib.sha256(json.dumps(pages, ensure_ascii=False).encode()).hexdigest()


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def import_image(request, pk):
    project = _project(pk, request.user)
    pages = _pages(project)
    saved, error = False, ''
    initial = {'version': project.updated_at.isoformat(), 'text_hash': _digest(pages)}
    form = ExistingImageForm(request.POST or None, request.FILES or None, initial=initial)
    written = None
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                project = Project.objects.select_for_update().get(pk=project.pk)
                pages = _pages(project)
                values = form.cleaned_data
                if values['version'] != project.updated_at.isoformat() or values['text_hash'] != _digest(pages):
                    raise ValueError('The project or grouped text changed. Reload before importing.')
                number = values['page']
                if number > len(pages) or not pages[number - 1].strip():
                    raise ValueError('Choose a current, nonempty page.')
                raw, extension = values['illustration']
                relative = Path('images/pages/imported') / (uuid.uuid4().hex + extension)
                written = project.artifact_dir() / relative
                written.parent.mkdir(parents=True, exist_ok=True)
                with written.open('xb') as stream:
                    stream.write(raw)
                page, _ = ProjectImagePage.objects.get_or_create(project=project, page_number=number)
                index = max(page.variants.values_list('variant_index', flat=True), default=0) + 1
                credit = 'Imported existing illustration. Reuse permission confirmed. Source/credit: ' + values['source_credit']
                variant = ProjectImagePageVariant.objects.create(page=page, variant_index=index,
                    image_model='uploaded-existing', image_path=relative.as_posix(),
                    image_revised_prompt=credit, status=ProjectImagePageVariant.STATUS_GENERATED)
                page.page_text = pages[number - 1]
                if values['select_main']:
                    page.preferred_variant = variant
                    page.image_path = variant.image_path
                    page.image_model = variant.image_model
                    page.image_revised_prompt = credit
                    page.status = ProjectImagePage.STATUS_GENERATED
                page.save()
                project.save(update_fields=['updated_at'])
            # No compile, publication, generation, or previous-version deletion.
            saved = True
            form = ExistingImageForm(initial={'version': project.updated_at.isoformat(), 'text_hash': _digest(pages)})
        except Exception as exc:
            if written:
                written.unlink(missing_ok=True)
            if not isinstance(exc, ValueError):
                raise
            error = str(exc)
    return render(request, 'projects/existing_image_import.html', {
        'project': project, 'form': form, 'saved': saved, 'error': error,
        'page_numbers': list(range(1, len(pages) + 1)),
        'variants': ProjectImagePageVariant.objects.filter(page__project=project).order_by('page__page_number', 'variant_index'),
    })
