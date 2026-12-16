import asyncio
import copy
import tempfile
import unittest
from pathlib import Path
from pipeline.parallel_readings import attach_parallel_readings
from pipeline.full_pipeline import FullPipelineSpec, run_full_pipeline

class ParallelReadingTests(unittest.TestCase):
    def setUp(self):
        self.text={'pages':[{'segments':[{'surface':'Original one.', 'tokens':[{'surface':'Original one.'}]}]},
                            {'segments':[{'surface':'Last verse.', 'tokens':[{'surface':'Last verse.'}]}]}]}
        self.package={'schema':1,'segments':[{'page':i,'segment':1,'original':t,
            'light':'Light [change]', 'modern':'<script>modern</script>', 'notes':'Separate notes',
            'verse_start':i,'verse_end':i} for i,t in enumerate(['Original one.','Last verse.'],1)]}

    def test_compile_has_separate_escaped_layers_and_retains_original(self):
        before=copy.deepcopy(self.text)
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run_full_pipeline(FullPipelineSpec(text_obj=self.text,
                parallel_readings=self.package,start_stage='compile_html',audio_mode='none',output_dir=Path(tmp))))
            files=list(Path(tmp).rglob('page_*.html'));self.assertEqual(len(files),2)
            output=next(p.read_text() for p in files if p.name=='page_2.html')
            self.assertIn('Last verse.',output);self.assertIn('Lightly edited',output)
            self.assertIn('&lt;script&gt;modern&lt;/script&gt;',output)
            self.assertNotIn('<script>modern</script>',output)
            self.assertIn('Verses 2–2',output)
        self.assertEqual(self.text,before)

    def test_stale_missing_reordered_and_invalid_layers_fail(self):
        packages=[]
        for key,value in [('original','Changed.'),('page',True),('light',{}),('verse_end',0)]:
            p=copy.deepcopy(self.package);p['segments'][0][key]=value;packages.append(p)
        packages.append({'schema':1,'segments':self.package['segments'][:1]})
        for p in packages:
            with self.subTest(package=p),self.assertRaises(ValueError):attach_parallel_readings(self.text,p)

    def test_layers_do_not_modify_any_audio_and_clear_removes_stale_layers(self):
        self.text['pages'][0]['segments'][0]['annotations']={'audio':{'path':'original.wav','engine':'recorded'}}
        attached=attach_parallel_readings(self.text,self.package)
        self.assertEqual(attached['pages'][0]['segments'][0]['annotations']['audio'],{'path':'original.wav','engine':'recorded'})
        cleared=attach_parallel_readings(attached,{})
        self.assertNotIn('parallel_readings',cleared['pages'][0]['segments'][0]['annotations'])
        self.assertIn('audio',cleared['pages'][0]['segments'][0]['annotations'])

    def test_regular_reader_preserves_explicit_verse_newlines(self):
        text={'pages':[{'segments':[{'surface':'Line one\nLine two\nLine three',
              'tokens':[{'surface':'Line one\nLine two\nLine three'}]}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run_full_pipeline(FullPipelineSpec(text_obj=text,
                start_stage='compile_html',audio_mode='none',output_dir=Path(tmp))))
            page=next(Path(tmp).rglob('page_1.html'));output=page.read_text()
            self.assertIn('Line one\nLine two\nLine three',output)
            css=(page.parent/'static/clara_styles_main.css').read_text()
            self.assertIn('.segment-surface, .reading-layer, .reading-notes p { white-space:pre-wrap; }',css)
