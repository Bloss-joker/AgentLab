"""Summarize only observed facts. Missing evidence is not a negative label."""
from math import ceil, isfinite


def numeric(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def quality(rows, version, keys):
    good = known = total = 0
    ids = {'intent' if k == 'expected_intent' else k for k in keys}
    for row in rows:
        case, result = row['case'], row['results'][version]
        if not any(case.get(k) for k in keys):
            continue
        total += 1
        values = [check['verdict'] for check in result['checks'] if check['id'] in ids]
        if 'fail' in values:
            known += 1
        elif values and all(x == 'pass' for x in values):
            known += 1
            good += 1
    return {'passed': good, 'known': known, 'total': total,
            'rate': round(100 * good / known, 1) if known else None}


def summarize(rows, version):
    obs = [row['results'][version]['observation'] for row in rows]
    replies = [o for o in obs if o.get('reply') and not o.get('error')]
    times = sorted(o['elapsed_ms'] for o in replies if numeric(o.get('elapsed_ms')))
    tokens = [o for o in replies if numeric(o.get('input_tokens')) and numeric(o.get('output_tokens'))]
    return {
        'responses': len(replies),
        'response_rate': round(100 * len(replies) / len(obs), 1),
        'p95_ms': round(times[ceil(.95 * len(times)) - 1], 2) if times else None,
        'timed': len(times),
        'input_tokens': sum(o['input_tokens'] for o in tokens) if tokens else None,
        'output_tokens': sum(o['output_tokens'] for o in tokens) if tokens else None,
        'token_samples': len(tokens),
        'intent': quality(rows, version, ('expected_intent',)),
        'tools': quality(rows, version, ('expected_tools', 'forbidden_tools')),
    }
