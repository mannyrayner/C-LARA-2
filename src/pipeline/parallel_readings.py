"""Attach source-bound study readings without changing original text or narration."""
import copy
import difflib
import html
import re
from .recorded_audio import text_digest


def attach_parallel_readings(text, package):
    result = copy.deepcopy(text)
    # Remove earlier layers even when the project setting has been cleared.
    rows = [(p, s, segment) for p, page in enumerate(result.get('pages', []), 1)
            for s, segment in enumerate(page.get('segments', []), 1)
            if segment.get('surface', '').strip()]
    for _, _, segment in rows:
        segment.setdefault('annotations', {}).pop('parallel_readings', None)
    if package is None or package == {}:
        return result
    if not isinstance(package, dict) or type(package.get('schema')) is not int or package['schema'] != 1:
        raise ValueError('Use parallel-reading schema 1.')
    supplied = package.get('segments')
    if not isinstance(supplied, list) or len(supplied) != len(rows):
        raise ValueError('Include all current passages in order.')
    for (p, s, segment), row in zip(rows, supplied):
        if not isinstance(row, dict) or any(type(row.get(k)) is not int or row[k] != value
                for k, value in [('page', p), ('segment', s)]):
            raise ValueError('Parallel-reading passage identities changed.')
        if not isinstance(row.get('original'), str) or text_digest(row['original']) != text_digest(segment['surface']):
            raise ValueError('Parallel readings no longer match the original wording.')
        layers = {'text_sha256': text_digest(segment['surface'])}
        for key in ('light', 'modern', 'notes'):
            value = row.get(key, '')
            if not isinstance(value, str) or len(value) > 20000:
                raise ValueError('Reading layers must be text of at most 20000 characters.')
            if key != 'notes' and not value.strip():
                raise ValueError('Supply both the lightly edited and modern readings.')
            layers[key] = value
        if 'verse_start' in row or 'verse_end' in row:
            a, b = row.get('verse_start'), row.get('verse_end')
            if type(a) is not int or type(b) is not int or not 1 <= a <= b:
                raise ValueError('Supply a positive ordered verse range.')
            layers.update(verse_start=a, verse_end=b)
        segment['annotations']['parallel_readings'] = layers
    return result


def render_light_edits(original, light):
    """Escape text and visibly distinguish changed wording, including deletions."""
    a, b = re.findall(r'\s+|\S+', original), re.findall(r'\s+|\S+', light)
    output = []
    for action, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        old, new = html.escape(''.join(a[i:j])), html.escape(''.join(b[k:l]))
        if action == 'equal':
            output.append(new)
        else:
            if old.strip():
                output.append('<del title="Omitted from light reading">' + old + '</del>')
            if new:
                output.append('<mark title="Changed wording">' + new + '</mark>')
    return ''.join(output)
