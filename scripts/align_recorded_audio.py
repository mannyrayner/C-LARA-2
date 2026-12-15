"""CLI compatibility wrapper for the shared review-only audio aligner."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pipeline.audio_alignment import align, tokens

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('segments', type=Path)
    parser.add_argument('asr', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--granularity', choices=['words', 'characters'], default='words')
    args = parser.parse_args()
    result = align(json.loads(args.segments.read_text()), json.loads(args.asr.read_text())['words'], args.granularity)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
