import copy
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
import wave

from pipeline.recorded_audio import attach_recorded_audio, file_digest, text_digest
from pipeline.recorded_audio_media import extract_reviewed_recording


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg required')
class RecordedMediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'recording.wav'
        with wave.open(str(self.source), 'wb') as w:
            w.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
            w.writeframes(struct.pack('<' + 'h' * 48000, *([1000] * 24000 + [2000] * 24000)))
        self.text = {'pages': [{'segments': [{'surface': 'First.'}, {'surface': 'Second.'}]}]}
        self.review = {'permission_confirmed': True, 'reader': 'Test reader', 'source': 'Permitted test recording',
                       'source_sha256': file_digest(self.source), 'segments': [
                           {'page': 1, 'segment': i+1, 'text_sha256': text_digest(t),
                            'start': i, 'end': i+1, 'approved': True}
                           for i, t in enumerate(['First.', 'Second.'])]}

    def extract(self, review=None, **kw):
        return extract_reviewed_recording(self.text, review or self.review, self.source,
                                          self.root / 'import', **kw)

    def test_real_extraction_preserves_source_and_maps_exact_samples(self):
        manifest = self.extract()
        dest = self.root / 'import'
        self.assertEqual(file_digest(dest / 'source.wav'), file_digest(self.source))
        self.assertEqual(json.loads((dest / 'manifest.json').read_text()), manifest)
        attached = attach_recorded_audio(self.text, manifest, dest)
        for i, value in enumerate([1000, 2000]):
            row = manifest['segments'][i]
            self.assertEqual(row['sha256'], file_digest(dest / row['file']))
            with wave.open(str(dest / row['file']), 'rb') as w:
                self.assertEqual(w.getnframes(), 24000)
                self.assertEqual(struct.unpack('<h', w.readframes(1))[0], value)
            self.assertEqual(attached['pages'][0]['segments'][i]['annotations']['audio']['engine'], 'recorded')
        with self.assertRaises(FileExistsError):
            self.extract()
        self.assertTrue((dest / 'manifest.json').is_file())

    def test_bad_review_cannot_create_import(self):
        mutations = [lambda r: r.update(permission_confirmed=False),
                     lambda r: r['segments'][0].update(approved=False),
                     lambda r: r['segments'][0].update(text_sha256='stale'),
                     lambda r: r['segments'][1].update(start=0.5),
                     lambda r: r['segments'][0].update(start=float('nan')),
                     lambda r: r['segments'].reverse(),
                     lambda r: r['segments'].pop()]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                review = copy.deepcopy(self.review); mutate(review)
                with self.assertRaises(ValueError):
                    self.extract(review)
                self.assertFalse((self.root / 'import').exists())

    def test_stale_source_and_out_of_bounds_leave_no_partial_import(self):
        for change in [{'source_sha256': 'wrong'}, {'max_duration': 1}, {'max_bytes': 10}]:
            with self.subTest(change=change):
                review = copy.deepcopy(self.review)
                limits = {k: v for k, v in change.items() if k.startswith('max_')}
                review.update({k: v for k, v in change.items() if not k.startswith('max_')})
                with self.assertRaises(ValueError):
                    self.extract(review, **limits)
                self.assertFalse((self.root / 'import').exists())
        self.review['segments'][-1]['end'] = 3
        with self.assertRaises(ValueError):
            self.extract()
        self.assertFalse((self.root / 'import').exists())

    def test_invalid_media_disguised_as_wav_cannot_open_playlist(self):
        self.source.write_text('#EXTM3U\nfile:///etc/passwd\n')
        self.review['source_sha256'] = file_digest(self.source)
        with self.assertRaises(ValueError):
            self.extract()
        self.assertFalse((self.root / 'import').exists())

    def test_failure_during_extraction_cleans_up_its_new_directory(self):
        from pipeline import recorded_audio_media as media
        original = media._run
        def fail_clip(args, **kwargs):
            if args[-1].endswith('clip_00002.wav'):
                raise ValueError('simulated extraction failure')
            return original(args, **kwargs)
        with patch.object(media, '_run', side_effect=fail_clip):
            with self.assertRaises(ValueError):
                self.extract()
        self.assertFalse((self.root / 'import').exists())
        self.assertTrue(self.source.exists())
