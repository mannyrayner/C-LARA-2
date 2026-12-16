import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('align_audio', Path(__file__).parents[1] / 'align_recorded_audio.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def heard(text):
    return [{'word': w, 'start': i, 'end': i+.8} for i, w in enumerate(text.split())]


class AlignmentTests(unittest.TestCase):
    def test_introduction_excluded_and_segments_preserved(self):
        r = module.align([{'id': 1, 'text': 'Matilda told lies'}, {'id': 2, 'text': 'her aunt heard'}],
                         heard('a recording introduction Matilda told lies her aunt heard ending'))
        self.assertEqual(r['edit_cost'], 0)
        self.assertEqual([s['start'] for s in r['segments']], [3, 6])
        self.assertFalse(r['publication_ready'])

    def test_missing_boundary_never_gets_an_invented_time(self):
        r = module.align([{'id': 1, 'text': 'Matilda told dreadful lies'}], heard('Matilda told dreadful'))
        self.assertIsNone(r['segments'][0]['end'])
        self.assertIn('missing_exact_boundary_anchor', r['segments'][0]['issues'])
        self.assertFalse(r['segments'][0]['review_span']['boundary_complete'])
        self.assertLess(r['segments'][0]['review_span']['matched_reference_units'],
                        r['segments'][0]['review_span']['reference_units'])

    def test_repeated_complete_reading_is_ambiguous(self):
        r = module.align([{'id': 1, 'text': 'one two three'}], heard('one two three pause one two three'))
        self.assertTrue(r['ambiguous'])

    def test_internal_misrecognition_preserved(self):
        r = module.align([{'id': 1, 'text': 'a souse throughout the house'}], heard('a south throughout the house'))
        self.assertIn('recognition_or_text_mismatch', r['segments'][0]['issues'])
        self.assertEqual(r['segments'][0]['text'], 'a souse throughout the house')

    def test_bad_timestamp_rejected(self):
        with self.assertRaises(ValueError):
            module.align([{'id': 1, 'text': 'hello'}], [{'word':'hello','start':float('nan'),'end':2}])

    def test_tercet_units_not_sentence_boundaries(self):
        r = module.align([{'id': 'tercet1', 'text': 'a b c'}, {'id':'tercet2','text':'d e f'}], heard('a b c d e f'))
        self.assertEqual(r['segments'][1]['start'], 3)

    def test_overlap_at_boundary_is_flagged_without_rewriting_timestamps(self):
        r = module.align([{'id':1,'text':'a b'},{'id':2,'text':'c d'}],
                         [{'word':w,'start':i,'end':i+1.1} for i,w in enumerate('a b c d'.split())])
        self.assertIn('overlapping_boundary_timestamps', r['segments'][0]['issues'])
        self.assertEqual(r['segments'][1]['start'], 2)

    def test_character_mode_handles_contractions_and_joined_words(self):
        text = "buio d'inferno aspro pelo m'offerse"
        r = module.align([{'id':1,'text':text}], heard("buio d inferno aspropelo m offerse"), 'characters')
        self.assertEqual(r['edit_cost'], 0)
        self.assertEqual(r['segments'][0]['start'], 0)
        self.assertEqual(r['segments'][0]['text'], text)

    def test_character_mode_does_not_invent_time_inside_merged_asr_item(self):
        r = module.align([{'id':1,'text':'aspro'},{'id':2,'text':'pelo'}], heard('aspropelo'), 'characters')
        self.assertIn('shared_asr_item_at_end', r['segments'][0]['issues'])
        self.assertIn('shared_asr_item_at_start', r['segments'][1]['issues'])

    def test_character_mode_requires_full_boundary_word(self):
        r = module.align([{'id':1,'text':'begin middle finish'}], heard('bad middle finish'), 'characters')
        self.assertIsNone(r['segments'][0]['start'])


if __name__ == '__main__':
    unittest.main()
