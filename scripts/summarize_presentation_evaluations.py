#!/usr/bin/env python3
"""Compare preserved experiment reports without changing their findings."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.presentations.evidence import validate_evidence
from backend.app.presentations.models import Evidence
from backend.app.presentations.pipeline import save_json


def inspect_round(folder):
    manifest = json.loads((folder / 'manifest.json').read_text())
    rows = []
    for run in manifest['runs']:
        path = Path(run['result']) if run.get('result') else None
        if path is None or not path.is_file():
            rows.append({'file': Path(run['file']).name, 'status': run['status']})
            continue
        result = json.loads(path.read_text())
        all_slides = {slide['number'] for slide in result['snapshot']['slides']}
        broken = []
        for check in result['checks']:
            _, errors = validate_evidence([Evidence.model_validate(item) for item in check['evidence']],
                                         result['snapshot'], set(check['slideNumbers']))
            if errors:
                broken.append({'id': check['id'], 'errors': errors})
        rows.append({'file': Path(run['file']).name, 'id': run['id'], 'status': result['outcome'],
            'engineVersion': result['engine']['version'], 'pages': len(all_slides), 'score': result['score']['value'],
            'counts': result['score']['counts'], 'coverage': result['score']['coverage'],
            'checks': len(result['checks']), 'requests': result['usage']['requests'], 'seconds': run.get('seconds'),
            'estimatedInputTokens': result['usage']['estimatedInputTokens'], 'diagnostics': result['diagnostics'],
            'independentlyReviewed': sum(bool(check.get('verification')) for check in result['checks']),
            'unverifiedRequirementPasses': [check['id'] for check in result['checks']
                if check['kind'] == 'requirement' and check['status'] == 'pass' and not check.get('verification')],
            'incompleteDeckVisualReviews': [check['id'] for check in result['checks']
                if check['scope'] == 'deck' and check['status'] == 'violation'
                and (set((check.get('verification') or {}).get('imageSlideNumbers', [])) != all_slides
                     or not (check.get('verification') or {}).get('imageCoverageComplete', True))],
            'brokenSourceReferences': broken,
            'revisedDecisions': [{'id': check['id'], 'from': check['initialAssessment']['status'],
                                 'to': check['status'], 'reason': check['explanation']}
                                for check in result['checks'] if check.get('initialAssessment')],
            'deckResults': {check['ruleId']: {'status': check['status'], 'explanation': check['explanation'],
                                            'evidenceSlides': sorted({item['slideNumber'] for item in check['evidence']})}
                            for check in result['checks'] if check['scope'] == 'deck'},
            'findings': [{'id': check['id'], 'kind': check['kind'], 'status': check['status'],
                          'explanation': check['explanation']} for check in result['checks']
                         if check['status'] in {'violation', 'uncertain', 'not_checked'}],
            'result': str(path)})
    return {'round': folder.name, 'model': manifest['model'], 'codeRevision': manifest['codeRevision'],
            'cacheHits': manifest.get('cacheHits', 0), 'runs': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rounds', nargs='+', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rounds = [inspect_round(folder) for folder in args.rounds]
    save_json(args.output.with_suffix('.json'), {'rounds': rounds})
    lines = ['# Presentation review experiments', '',
             'Scores and verdicts are tool outputs. They are not measurements of reviewer accuracy.', '',
             '| Round | Presentation | Slides | Outcome | Score | Reviewed / planned | Requests |',
             '|---|---|---:|---|---:|---:|---:|']
    for round in rounds:
        for run in round['runs']:
            lines.append(f"| {round['round']} | {run['file']} | {run.get('pages','—')} | {run['status']} | "
                         f"{run.get('score') if run.get('score') is not None else '—'} | "
                         f"{run.get('independentlyReviewed','—')} / {run.get('checks','—')} | {run.get('requests','—')} |")
    for round in rounds:
        lines += ['', f"## {round['round']}", '', f"Source-analysis cache hits: {round['cacheHits']}"]
        for run in round['runs']:
            lines += ['', f"### {run['file']}", '']
            for finding in run.get('findings', []):
                lines.append(f"- {finding['id']} ({finding['status']}): {finding['explanation']}")
            for revised in run.get('revisedDecisions', []):
                lines.append(f"- Revised {revised['id']}: {revised['from']} → {revised['to']}")
            if run.get('brokenSourceReferences'):
                lines.append(f"- Broken source references: {len(run['brokenSourceReferences'])}")
            if run.get('incompleteDeckVisualReviews'):
                lines.append('- Incomplete deck image review: ' + ', '.join(run['incompleteDeckVisualReviews']))
    args.output.with_suffix('.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(json.dumps({'rounds':len(rounds),'runs':sum(len(round['runs']) for round in rounds),
                      'output':str(args.output.with_suffix('.json'))}))


if __name__ == '__main__':
    main()
