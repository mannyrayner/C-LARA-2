"""Decode a local recording and extract an explicitly reviewed clip set.

No recognition, network calls or publication. Callers enforce editor permission,
upload limits and private storage; this service never accepts URLs or archives.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import wave

from .recorded_audio import _time, attach_recorded_audio, file_digest, text_digest


def _run(args: list[str], timeout: int = 120) -> str:
    try:
        return subprocess.run(args, check=True, capture_output=True, text=True,
                              timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        # Do not expose tool stderr or filesystem paths through a web response.
        raise ValueError('Recording could not be decoded or extracted.') from exc


def extract_reviewed_recording(text: dict, review: dict, source: Path,
                               destination: Path, *, max_bytes: int = 536870912,
                               max_duration: float = 7200, progress=None) -> dict:
    """Create a new private directory containing source, WAV clips and manifest.

    Review has reader/source credits, permission_confirmed, source_sha256, and a
    complete list of page/segment/text_sha256/start/end/approved rows. Existing
    destinations are never overwritten. The manifest is written only after full
    decoding and validation; failed attempts remove only their new directory.
    A subsequent request must reuse an existing successful import, not replace it.
    """
    report = progress or (lambda phase, completed, total: None)
    source, destination = Path(source), Path(destination)
    if not isinstance(review, dict) or review.get('permission_confirmed') is not True:
        raise ValueError('Permission to reuse this recording is required.')
    if not all(isinstance(review.get(k), str) and review[k].strip()
               for k in ('reader', 'source')):
        raise ValueError('Reader and source credits are required.')
    if not source.is_file() or source.suffix.lower() not in {'.wav', '.mp3', '.ogg', '.m4a', '.webm', '.flac'}:
        raise ValueError('A supported local recording is required.')
    if source.stat().st_size > max_bytes:
        raise ValueError('Recording exceeds the upload size limit.')
    input_format = {'.wav': 'wav', '.mp3': 'mp3', '.ogg': 'ogg',
                    '.m4a': 'mov', '.webm': 'matroska', '.flac': 'flac'}[source.suffix.lower()]
    rows = review.get('segments')
    expected = {(p, s): seg['surface']
                for p, page in enumerate(text.get('pages', []), 1)
                for s, seg in enumerate(page.get('segments', []), 1)
                if seg.get('surface', '').strip()}
    if not expected or not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError('Supply every current text segment exactly once.')
    seen, previous_end = set(), 0.0
    normalized = []
    for row in rows:
        if not isinstance(row, dict) or any(type(row.get(k)) is not int for k in ('page', 'segment')):
            raise ValueError('Each recording needs integer page and segment coordinates.')
        key = row['page'], row['segment']
        if key not in expected or key in seen or list(expected)[len(seen)] != key:
            raise ValueError('Review rows must match source text order exactly.')
        if row.get('approved') is not True or row.get('text_sha256') != text_digest(expected[key]):
            raise ValueError('Review approval must match the current text.')
        start, end = _time(row.get('start')), _time(row.get('end'))
        if start < previous_end or start >= end:
            raise ValueError('Reviewed intervals must be ordered and non-overlapping.')
        normalized.append({**row, 'start': start, 'end': end})
        previous_end = end
        seen.add(key)
    report('validating_source', 0, len(rows))
    # Exclusive creation: an uncertain retry cannot overwrite a prior success.
    destination.mkdir(parents=False, exist_ok=False)
    try:
        snapshot = destination / ('source' + source.suffix.lower())
        shutil.copyfile(source, snapshot)
        if snapshot.stat().st_size > max_bytes or file_digest(snapshot) != review.get('source_sha256'):
            raise ValueError('The source recording changed since review.')
        probe = json.loads(_run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe',
                                '-f', input_format, '-show_format', '-show_streams', '-of', 'json', str(snapshot)]))
        streams = probe.get('streams', [])
        if not streams or any(s.get('codec_type') != 'audio' for s in streams):
            raise ValueError('Use an audio-only recording.')
        duration = _time(probe.get('format', {}).get('duration'))
        if not 0 < duration <= max_duration or previous_end > duration:
            raise ValueError('Reviewed intervals exceed the recording duration or limit.')
        _run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-protocol_whitelist',
              'file,pipe', '-f', input_format, '-i', str(snapshot), '-map', '0:a:0', '-f', 'null', '-'])
        report('source_decoded', 0, len(rows))
        clips = []
        for i, row in enumerate(normalized, 1):
            filename = f'clip_{i:05d}.wav'
            clip = destination / filename
            _run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-protocol_whitelist',
                  'file,pipe', '-f', input_format, '-i', str(snapshot), '-ss', str(row['start']),
                  '-t', str(row['end'] - row['start']), '-map', '0:a:0',
                  '-ac', '1', '-ar', '24000', '-c:a', 'pcm_s16le', str(clip)])
            with wave.open(str(clip), 'rb') as wav:
                actual = wav.getnframes() / wav.getframerate()
            if actual <= 0 or abs(actual - (row['end'] - row['start'])) > 0.05:
                raise ValueError('Extracted audio duration does not match the reviewed interval.')
            clips.append({**row, 'file': filename, 'sha256': file_digest(clip)})
            report('extracting', i, len(rows))
        manifest = {'schema': 1, 'permission_confirmed': True,
                    'reader': review['reader'], 'source': review['source'],
                    'source_file': snapshot.name, 'source_sha256': file_digest(snapshot),
                    'source_duration': duration, 'segments': clips}
        attach_recorded_audio(text, manifest, destination)
        (destination / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        report('clips_validated', len(rows), len(rows))
        return manifest
    except Exception:
        shutil.rmtree(destination)
        raise
