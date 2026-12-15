"""Recording import rejects stale or unreviewed media and compiles without ASR/TTS."""
import asyncio
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

from pipeline.recorded_audio import attach_recorded_audio, file_digest, text_digest, timings_from_labels
from pipeline.full_pipeline import FullPipelineSpec, run_full_pipeline


class RecordedAudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clip = self.root / 'voice.wav'
        with wave.open(str(self.clip), 'wb') as wav:
            wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            wav.writeframes(b'\0\0' * 800)
        self.text = {'pages': [{'annotations': {'audio': {'path': 'old-page.wav'}},
            'segments': [{'surface': 'Lume vi è dato.', 'tokens': [{'surface': 'Lume', 'annotations': {'audio': {'path': 'word.wav'}}}],
                          'annotations': {'audio': {'path': 'old-tts.wav'}, 'translation': 'Light is given to you.'}}]}]}
        self.row = {'page': 1, 'segment': 1, 'text_sha256': text_digest('Lume vi è dato.'),
                    'file': 'voice.wav', 'sha256': file_digest(self.clip), 'approved': True,
                    'start': 2, 'end': 2.1}
        self.manifest = {'schema': 1, 'reader': 'Example reader', 'source': '<source & credit>',
                         'permission_confirmed': True, 'segments': [self.row]}

    def test_attachment_preserves_text_tokens_and_source(self):
        original = copy.deepcopy(self.text)
        result = attach_recorded_audio(self.text, self.manifest, self.root)
        seg = result['pages'][0]['segments'][0]
        self.assertEqual(seg['annotations']['audio']['engine'], 'recorded')
        self.assertEqual(seg['surface'], original['pages'][0]['segments'][0]['surface'])
        self.assertEqual(seg['tokens'], original['pages'][0]['segments'][0]['tokens'])
        self.assertNotIn('audio', result['pages'][0]['annotations'])
        self.assertEqual(self.text, original)

    def test_stale_text_or_changed_file_rejected(self):
        self.text['pages'][0]['segments'][0]['surface'] = 'Lume non vi è dato.'
        with self.assertRaisesRegex(ValueError, 'wording changed'):
            attach_recorded_audio(self.text, self.manifest, self.root)
        self.text['pages'][0]['segments'][0]['surface'] = 'Lume vi è dato.'
        self.clip.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'clip changed'):
            attach_recorded_audio(self.text, self.manifest, self.root)

    def test_permission_and_review_are_required(self):
        for key in ('permission_confirmed',):
            self.manifest[key] = False
            with self.assertRaisesRegex(ValueError, 'Permission'):
                attach_recorded_audio(self.text, self.manifest, self.root)
            self.manifest[key] = True
        self.row['approved'] = False
        with self.assertRaisesRegex(ValueError, 'approval'):
            attach_recorded_audio(self.text, self.manifest, self.root)

    def test_missing_duplicate_unknown_segments_rejected(self):
        for rows in ([], [self.row, self.row], [{**self.row, 'page': 2}]):
            with self.subTest(rows=rows):
                with self.assertRaises(ValueError):
                    attach_recorded_audio(self.text, {**self.manifest, 'segments': rows}, self.root)

    def test_escaping_paths_and_symlinks_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside) / 'outside.wav'
            target.write_bytes(self.clip.read_bytes())
            (self.root / 'link.wav').symlink_to(target)
            for file in ('../outside.wav', str(target), 'link.wav', 'a\\b.wav'):
                with self.subTest(file=file):
                    with self.assertRaises(ValueError):
                        attach_recorded_audio(self.text, {**self.manifest, 'segments': [{**self.row, 'file': file}]}, self.root)

    def test_bad_intervals_rejected(self):
        for start, end in ((True, 3), (2, 1), (0, float('inf')), (None, 1)):
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    attach_recorded_audio(self.text, {**self.manifest, 'segments': [{**self.row, 'start': start, 'end': end}]}, self.root)

    def test_whitespace_and_unicode_layout_only_does_not_change_digest(self):
        self.assertEqual(text_digest('Lume vi e\u0300 dato.\n'), text_digest('Lume  vi è dato.'))
        self.assertNotEqual(text_digest('Lume vi è dato.'), text_digest('Lume vi è dato?'))

    def test_empty_segments_do_not_keep_previous_narration(self):
        self.text['pages'][0]['segments'].append({'surface': ' ', 'tokens': [],
            'annotations': {'audio': {'path': 'unrelated-old-tts.wav'}}})
        result = attach_recorded_audio(self.text, self.manifest, self.root)
        self.assertNotIn('audio', result['pages'][0]['segments'][1]['annotations'])

    def test_no_asr_interval_labels_preserve_authoritative_words(self):
        segments = [{'id': 'a', 'text': 'unknown-language supplied text'}, {'id': 'b', 'text': 'second supplied segment'}]
        result = timings_from_labels(segments, '0.5\t1\ta\n1.2\t2\tb', duration=3)
        self.assertEqual([r['text'] for r in result['segments']], [s['text'] for s in segments])
        self.assertEqual(result['segments'][1]['start'], 1.2)
        self.assertFalse(result['publication_ready'])
        self.assertTrue(all(r['status'] == 'needs_listening_review' for r in result['segments']))

    def test_point_labels_require_explicit_end_and_order(self):
        segments = [{'id': 1, 'text': 'one'}, {'id': 2, 'text': 'two'}]
        result = timings_from_labels(segments, '0\t0\t1\n1\t1\t2\n2\t2\t__end__', duration=2)
        self.assertEqual(result['segments'][1]['end'], 2)
        bad = ['0\t0\t1\n1\t1\t2', '1\t1\t1\n0\t0\t2\n2\t2\t__end__',
               '0\t1\t2\n1\t2\t1', '0\t1.5\t1\n1\t2\t2', '0\t1\t1\n1\t3\t2',
               'nan\t1\t1\n1\t2\t2', '0\t0\t1\n1\t2\t2']
        for labels in bad:
            with self.subTest(labels=labels):
                with self.assertRaises(ValueError):
                    timings_from_labels(segments, labels, duration=2)

    def test_recorded_pipeline_compiles_and_recompiles_without_ai_or_tts(self):
        for start in ('audio', 'compile_html'):
            with self.subTest(start=start), patch('pipeline.full_pipeline.OpenAIClient') as ai, patch('pipeline.full_pipeline.annotate_audio') as tts:
                result = asyncio.run(run_full_pipeline(FullPipelineSpec(text_obj=self.text,
                    start_stage=start, end_stage='compile_html', audio_mode='recorded',
                    recorded_audio_manifest=self.manifest, recorded_audio_root=self.root,
                    output_dir=self.root / start)))
                ai.assert_not_called()
                tts.assert_not_called()
                html_files = list((self.root / start).rglob('*.html'))
                text = '\n'.join(f.read_text() for f in html_files)
                self.assertIn('Example reader', text)
                self.assertIn('&lt;source &amp; credit&gt;', text)
                self.assertNotIn('old-tts.wav', text)
                compiled_audio = list((self.root / start).rglob('*.wav'))
                self.assertTrue(any(f.read_bytes() == self.clip.read_bytes() for f in compiled_audio))
                self.assertEqual(result['text']['pages'][0]['segments'][0]['surface'], 'Lume vi è dato.')

    def test_missing_manifest_never_falls_back_to_tts(self):
        with patch('pipeline.full_pipeline.annotate_audio') as tts:
            with self.assertRaisesRegex(ValueError, 'reviewed manifest'):
                asyncio.run(run_full_pipeline(FullPipelineSpec(text_obj=self.text,
                    start_stage='audio', end_stage='audio', audio_mode='recorded')))
            tts.assert_not_called()
