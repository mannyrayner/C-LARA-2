"""Known-text timing imports and reviewed recorded narration, independent of ASR.

This module performs no recognition, paid calls, publication or file extraction.
Upload permissions and editor authorization belong to the calling application.
"""
from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path, PurePosixPath
import re
import unicodedata
from typing import Any


def text_digest(text: str) -> str:
    """Ignore layout whitespace, preserving wording, case and punctuation."""
    normalized = ' '.join(unicodedata.normalize('NFC', text).split())
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _time(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError('Times must be finite nonnegative numbers.')
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError('Times must be finite nonnegative numbers.') from exc
    if not math.isfinite(result) or result < 0:
        raise ValueError('Times must be finite nonnegative numbers.')
    return result


def timings_from_labels(segments: list[dict], labels: str, *, duration: float,
                        end_label: str = '__end__') -> dict:
    """Import Audacity interval labels, or ordered point labels plus a final marker.

    TSV rows are start, end, segment id. For point labels start equals end; the
    explicit terminal label determines the last end. Nothing infers spoken words
    from pauses or pretends the supplied labels establish a correct reading.
    """
    duration = _time(duration)
    if not segments or any(not isinstance(s.get('text'), str) or not s['text'].strip()
                           for s in segments):
        raise ValueError('Nonempty authoritative text segments are required.')
    ids = [str(s['id']) for s in segments]
    if len(set(ids)) != len(ids) or end_label in ids:
        raise ValueError('Segment labels must be unique and distinct from the end marker.')
    rows = []
    for line in labels.splitlines():
        if not line.strip():
            continue
        fields = line.split('\t')
        if len(fields) != 3:
            raise ValueError('Each Audacity label needs start, end and label, separated by tabs.')
        start, end = _time(fields[0]), _time(fields[1])
        if end < start or end > duration:
            raise ValueError('Label interval is outside the source recording.')
        rows.append((start, end, fields[2].strip()))
    if not rows:
        raise ValueError('No timing labels were supplied.')
    if all(a == b for a, b, _ in rows):
        if [r[2] for r in rows] != ids + [end_label]:
            raise ValueError('Point labels must follow text order and include the final end marker.')
        intervals = [(rows[i][0], rows[i+1][0]) for i in range(len(ids))]
    elif all(a < b for a, b, _ in rows):
        if [r[2] for r in rows] != ids:
            raise ValueError('Interval labels must match every text segment once, in order.')
        intervals = [(a, b) for a, b, _ in rows]
    else:
        raise ValueError('Point and interval labels cannot be mixed.')
    previous_end = 0.0
    results = []
    for segment, (start, end) in zip(segments, intervals):
        if start >= end or start < previous_end:
            raise ValueError('Intervals must be nonempty, ordered and non-overlapping.')
        previous_end = end
        results.append({**segment, 'start': start, 'end': end,
                        'text_sha256': text_digest(segment['text']),
                        'timing_source': 'audacity_labels', 'status': 'needs_listening_review'})
    return {'schema': 1, 'method': 'imported_labels', 'publication_ready': False,
            'segments': results}


def _clip(root: Path, filename: Any, expected_hash: Any) -> Path:
    if not isinstance(filename, str) or '\\' in filename:
        raise ValueError('Clip file must be a relative path inside the imported media directory.')
    relative = PurePosixPath(filename)
    if relative.is_absolute() or '..' in relative.parts or not relative.parts:
        raise ValueError('Clip file must stay inside the imported media directory.')
    path = (root / filename).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('Imported clip is missing or outside the media directory.')
    if path.suffix.lower() not in {'.wav', '.mp3', '.ogg', '.m4a', '.webm'}:
        raise ValueError('Unsupported recorded-audio file type.')
    if not isinstance(expected_hash, str) or not re.fullmatch('[0-9a-f]{64}', expected_hash):
        raise ValueError('Each approved clip needs its SHA-256 digest.')
    if file_digest(path) != expected_hash:
        raise ValueError('An imported clip changed since review.')
    return path


def attach_recorded_audio(text: dict, manifest: dict, media_root: Path) -> dict:
    """Attach a complete, reviewed clip set to the exact current segment texts.

    Coordinates are one-based page/segment pairs, not inferred from filenames.
    The caller must validate uploaded media before generating this manifest.
    No old page narration or segment TTS survives; existing lexical audio does.
    """
    if not isinstance(manifest, dict) or type(manifest.get('schema')) is not int or manifest.get('schema') != 1:
        raise ValueError('Unsupported recorded-audio manifest.')
    if manifest.get('permission_confirmed') is not True:
        raise ValueError('Permission to reuse the recording must be confirmed.')
    reader, source = manifest.get('reader'), manifest.get('source')
    if not isinstance(reader, str) or not reader.strip() or not isinstance(source, str) or not source.strip():
        raise ValueError('Reader and source credits are required.')
    root = Path(media_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('An imported media directory is required.')
    result = copy.deepcopy(text)
    expected = {}
    for p, page in enumerate(result.get('pages', []), 1):
        for s, segment in enumerate(page.get('segments', []), 1):
            segment.get('annotations', {}).pop('audio', None)
            if segment.get('surface', '').strip():
                expected[p, s] = segment
    if not expected:
        raise ValueError('Segmented source text is required before recording import.')
    rows = manifest.get('segments')
    if not isinstance(rows, list):
        raise ValueError('Recorded-audio segments must be a list.')
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or any(type(row.get(k)) is not int for k in ('page', 'segment')):
            raise ValueError('Each clip needs integer page and segment coordinates.')
        key = (row['page'], row['segment'])
        if key not in expected or key in seen:
            raise ValueError('Unknown or duplicate recording segment.')
        seen.add(key)
        segment = expected[key]
        if row.get('text_sha256') != text_digest(segment['surface']):
            raise ValueError('The source wording changed since recording review.')
        if row.get('approved') is not True:
            raise ValueError('Each proposed clip needs explicit review approval before import.')
        path = _clip(root, row.get('file'), row.get('sha256'))
        annotation = {'path': str(path), 'engine': 'recorded', 'reader': reader.strip(),
                      'source': source.strip(), 'text_sha256': row['text_sha256'],
                      'sha256': row['sha256']}
        if 'start' in row or 'end' in row:
            start, end = _time(row.get('start')), _time(row.get('end'))
            if start >= end:
                raise ValueError('Source recording interval must be nonempty.')
            annotation.update(source_start=start, source_end=end)
        segment.setdefault('annotations', {})['audio'] = annotation
    if seen != set(expected):
        raise ValueError('Recorded narration is incomplete; supply an approved clip for every segment.')
    for page in result['pages']:
        page.get('annotations', {}).pop('audio', None)
    return result
