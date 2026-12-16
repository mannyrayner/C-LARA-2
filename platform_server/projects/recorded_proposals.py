"""Validate saved recognition proposals without recognition calls or text changes."""
import json
from pipeline.recorded_audio import _time, text_digest


def import_proposals(rows, payload, source_sha256):
    if len(payload) > 1024 * 1024:
        raise ValueError('Use a proposal package smaller than 1 MB.')
    try:
        data = json.loads(payload)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError('Use a valid JSON proposal package.') from exc
    if not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1:
        raise ValueError('Use proposal schema 1.')
    if data.get('source_sha256') != source_sha256:
        raise ValueError('These proposals belong to a different source recording.')
    duration = _time(data.get('duration'))
    if duration <= 0:
        raise ValueError('Supply a positive recording duration.')
    segments = data.get('segments')
    if not isinstance(segments, list) or len(segments) != len(rows):
        raise ValueError('Include every current passage once, in order.')
    output = []
    for row, segment in zip(rows, segments):
        if not isinstance(segment, dict) or any(type(segment.get(key)) is not int or
                segment[key] != row[key] for key in ('page', 'segment')):
            raise ValueError('Proposal passage identities must match the current text order.')
        if not isinstance(segment.get('text'), str) or text_digest(segment['text']) != row['text_sha256']:
            raise ValueError('Proposal text differs from the authoritative passage.')
        proposals = segment.get('proposals')
        if not isinstance(proposals, list) or len(proposals) > 6:
            raise ValueError('Supply at most six alternatives per passage; use an empty list for no match.')
        validated = []
        for proposal in proposals:
            if not isinstance(proposal, dict):
                raise ValueError('Each proposal must be an object.')
            start, end = _time(proposal.get('start')), _time(proposal.get('end'))
            if start >= end or end > duration:
                raise ValueError('Proposal intervals must fit the supplied duration.')
            recognizer, heard = proposal.get('recognizer'), proposal.get('heard', '')
            issues = proposal.get('issues', [])
            complete = proposal.get('boundary_complete', False)
            if not isinstance(recognizer, str) or not recognizer.strip() or len(recognizer) > 200:
                raise ValueError('Name the recognizer for every alternative.')
            if not isinstance(heard, str) or len(heard) > 20000 or not isinstance(complete, bool):
                raise ValueError('Supply recognized words and a boolean boundary indication.')
            if not isinstance(issues, list) or len(issues) > 50 or any(
                    not isinstance(issue, str) or len(issue) > 200 for issue in issues):
                raise ValueError('Supply a short list of recognition warnings.')
            validated.append({'start': start, 'end': end, 'recognizer': recognizer,
                              'heard': heard, 'issues': issues, 'boundary_complete': complete})
        # A proposal is not an accepted cut. Retain the authoritative row and
        # history; force an explicit choice/manual timing and fresh judgements.
        output.append({**row, 'proposals': validated, 'start': '', 'end': '',
                       'words': '', 'join': '', 'approved': False,
                       'timing_source': 'recognition_proposals'})
    return output
