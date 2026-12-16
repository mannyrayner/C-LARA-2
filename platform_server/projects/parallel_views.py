"""Private import of source-bound study readings; no paid calls or publication."""
import json
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from pipeline.parallel_readings import attach_parallel_readings
from .models import Project
from .recorded_views import _project, _current_text


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def readings(request, pk):
    project = _project(pk, request.user)
    error, saved = '', False
    if request.method == 'POST':
        with transaction.atomic():
            project = Project.objects.select_for_update().get(pk=project.pk)
            try:
                if request.POST.get('version') != project.updated_at.isoformat():
                    raise ValueError('The project changed. Reload before replacing the readings.')
                payload = request.POST.get('readings_json', '')
                if len(payload) > 1024 * 1024:
                    raise ValueError('Use a reading package smaller than 1 MB.')
                package = {} if request.POST.get('action') == 'clear' else json.loads(payload)
                if not isinstance(package, dict):
                    raise ValueError('Use a JSON reading package.')
                text = _current_text(project)
                if not text:
                    raise ValueError('Group the original project text first.')
                attach_parallel_readings(text, package)
                project.parallel_readings_history = project.parallel_readings_history + [{
                    'package': project.parallel_readings, 'at': timezone.now().isoformat(),
                    'changed_by': request.user.pk}]
                project.parallel_readings = package
                project.save(update_fields=['parallel_readings', 'parallel_readings_history', 'updated_at'])
                saved = True
            except (ValueError, TypeError, RecursionError) as exc:
                error = str(exc) if isinstance(exc, ValueError) else 'Use a valid JSON reading package.'
    return render(request, 'projects/parallel_readings.html', {'project':project,
        'package_json':json.dumps(project.parallel_readings, ensure_ascii=False, indent=2),
        'version':project.updated_at.isoformat(), 'error':error, 'saved':saved})
