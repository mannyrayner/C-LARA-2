"""Offline, review-only alignment of authoritative segments to timestamped ASR.

Input: segments [{id, text}], ASR {words:[{word,start,end,probability?}]}.
No recognition, network calls, uploads or publication. Times are proposals only.
"""
import argparse
from array import array
import json
import math
from pathlib import Path
import re
import unicodedata


def tokens(text, granularity='words'):
    text = unicodedata.normalize('NFKC', text).casefold().replace('’', "'")
    if granularity == 'characters':
        return list(''.join(re.findall(r"[^\W_]+", text, re.UNICODE)))
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*", text, re.UNICODE)


def align(segments, words, granularity='words'):
    if granularity not in {'words', 'characters'}:
        raise ValueError('Unknown granularity')
    source, ranges = [], []
    for segment in segments:
        start = len(source)
        source.extend(tokens(segment['text'], granularity))
        if len(source) == start:
            raise ValueError('Empty source segment')
        ranges.append((start, len(source)))
    recognized, origin = [], []
    previous_start = 0.0
    for index, word in enumerate(words):
        start, end = float(word['start']), float(word['end'])
        if not all(math.isfinite(v) for v in (start, end)) or start < 0 or end < start or start < previous_start:
            raise ValueError('ASR timestamps must be finite, nonnegative and monotone')
        previous_start = start
        ts = tokens(word['word'], granularity)
        recognized.extend(ts)
        origin.extend([index] * len(ts))
    n, m = len(source), len(recognized)
    if not n or not m:
        raise ValueError('Source and recognized words required')
    if n * m > 64_000_000:
        raise ValueError('Pilot limit exceeded: split input at verified anchors')
    # Semiglobal edit distance: unrelated recording introductions and endings
    # are free, but every reference token must be accounted for.
    previous = array('I', [0] * (m + 1))
    trace = [bytearray(m + 1)]
    for i, token in enumerate(source, 1):
        row = array('I', [i] + [0] * m)
        direction = bytearray(m + 1)
        direction[0] = 2
        for j, heard in enumerate(recognized, 1):
            options = (previous[j-1] + (token != heard), row[j-1] + 1, previous[j] + 1)
            step = min(range(3), key=options.__getitem__)
            row[j], direction[j] = options[step], step
        trace.append(direction)
        previous = row
    cost = min(previous)
    endpoints = [j for j, value in enumerate(previous) if value == cost]
    end = endpoints[0]
    i, j, mapping, mismatches = n, end, {}, []
    while i:
        step = trace[i][j]
        if step == 0:
            i, j = i-1, j-1
            if source[i] == recognized[j]:
                mapping[i] = j
            else:
                mismatches.append({'source_index': i, 'expected': source[i], 'heard': recognized[j]})
        elif step == 1:
            j -= 1
            mismatches.append({'source_index': i, 'expected': None, 'heard': recognized[j]})
        else:
            i -= 1
            mismatches.append({'source_index': i, 'expected': source[i], 'heard': None})
    ambiguous = any(abs(other-end) > n//2 for other in endpoints)
    results = []
    for segment, (first, stop) in zip(segments, ranges):
        issues = []
        local = [x for x in mismatches if first <= x['source_index'] < stop]
        if local:
            issues.append('recognition_or_text_mismatch')
        anchored = first in mapping and stop-1 in mapping
        if anchored and granularity == 'characters':
            # Require the complete boundary words, not coincidental first/last
            # letters. Spacing and apostrophe differences may cross ASR items.
            edge_words = tokens(segment['text'])
            left = len(tokens(edge_words[0], 'characters'))
            right = len(tokens(edge_words[-1], 'characters'))
            for lo, hi in ((first, first+left), (stop-right, stop)):
                aligned = [mapping.get(k) for k in range(lo, hi)]
                if any(k is None for k in aligned) or aligned != list(range(aligned[0], aligned[0]+hi-lo)):
                    anchored = False
        if not anchored:
            issues.append('missing_exact_boundary_anchor')
        if ambiguous:
            issues.append('ambiguous_repeated_passage')
        start_time = end_time = None
        if anchored:
            a, b = origin[mapping[first]], origin[mapping[stop-1]]
            start_time, end_time = words[a]['start'], words[b]['end']
            if (a and words[a]['start'] < words[a-1]['end']) or (b+1 < len(words) and words[b+1]['start'] < words[b]['end']):
                issues.append('overlapping_boundary_timestamps')
            if any(w.get('probability', 1) < .6 for w in words[a:b+1]):
                issues.append('low_asr_confidence')
            # A tokenized ASR item may span two reference tokens; never claim
            # an intra-item boundary that the recognizer did not supply.
            if first and first-1 in mapping and origin[mapping[first-1]] == a:
                issues.append('shared_asr_item_at_start')
            if stop in mapping and origin[mapping[stop]] == b:
                issues.append('shared_asr_item_at_end')
        matched = [mapping[k] for k in range(first, stop) if k in mapping]
        review_span = None
        if matched:
            review_span = {
                'start': words[origin[matched[0]]]['start'],
                'end': words[origin[matched[-1]]]['end'],
                'matched_reference_units': len(matched),
                'reference_units': stop-first,
                'boundary_complete': anchored,
                'warning': 'Matched span only; unmatched boundary text may be outside this interval.' if not anchored else 'Candidate only; inspect words and acoustic cuts.'}
        results.append({'id': segment['id'], 'text': segment['text'], 'start': start_time,
                        'end': end_time, 'issues': issues, 'mismatches': local,
                        'review_span': review_span,
                        'status': 'needs_review' if issues else 'candidate_needs_listening'})
    return {'schema': 1, 'method': 'semiglobal_edit_distance', 'granularity': granularity, 'edit_cost': cost,
            'reference_units': n, 'reference_tokens': sum(len(tokens(s['text'])) for s in segments),
            'edit_rate': cost/n, 'edit_rate_unit': granularity, 'ambiguous': ambiguous,
            'publication_ready': False, 'segments': results}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('segments', type=Path)
    parser.add_argument('asr', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--granularity', choices=['words', 'characters'], default='words')
    args = parser.parse_args()
    result = align(json.loads(args.segments.read_text()), json.loads(args.asr.read_text())['words'], args.granularity)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
