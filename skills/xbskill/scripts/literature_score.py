"""Report incomplete literature assessments without inventing an overall score.

Input: UTF-8 JSON containing scope, evidence, scores (eight values 0..4/null).
This calculator never activates knowledge or judges source permissions.
"""
import argparse
import json
from pathlib import Path

WEIGHTS = (10, 15, 15, 10, 15, 10, 5, 20)


def assess(record):
    if not isinstance(record, dict) or not record.get('scope'):
        raise ValueError('assessment requires an explicit chapter/task scope')
    scores = record.get('scores')
    evidence = record.get('evidence')
    if not isinstance(scores, list) or len(scores) != 8:
        raise ValueError('scores must have eight entries')
    if not isinstance(evidence, list) or len(evidence) != 8:
        raise ValueError('evidence must have eight entries')
    for score, citation in zip(scores, evidence):
        if score is not None and (type(score) is not int or not 0 <= score <= 4):
            raise ValueError('scores must be integers 0..4 or null')
        if score is not None and (not isinstance(citation, str) or not citation.strip()):
            raise ValueError('each observed score requires evidence')
    observed = sum(w for w, s in zip(WEIGHTS, scores) if s is not None)
    subtotal = sum(w*s/4 for w, s in zip(WEIGHTS, scores) if s is not None)
    return dict(status='candidate_only', observed_points=subtotal,
                observed_weight=observed, possible_range=[subtotal, subtotal+100-observed],
                total=subtotal if observed == 100 else None,
                activation_authorized=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('assessment', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(assess(json.loads(args.assessment.read_text(encoding='utf-8'))), ensure_ascii=False))
    except (ValueError, OSError) as exc:
        parser.exit(2, f'ERROR literature assessment: {exc}\n')
