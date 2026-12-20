"""Verify the bundled 2.7.4 vs 2.8.0 HTTP runs, then print medians across runs."""
from collections import defaultdict
import json
from pathlib import Path
import re
from statistics import median

ROOT = Path(__file__).resolve().parents[1] / 'docs' / 'bench280'


def check_run(version, delay, run):
    path = ROOT / f'v{version}-{delay}-{run}.jsonl'
    rows = [json.loads(s) for s in path.read_text(encoding='utf8').splitlines()]
    assert rows[0]['commit_delay_ms'] == delay and rows[0]['sync'] == 'FULL'
    assert rows[1]['version'].replace('.', '') == str(version)
    assert rows[1]['client_cpus'] == rows[1]['server_cpus'] == [0, 1]
    assert rows[-1]['complete'] and rows[-2]['admission']['queue_timeout_total'] == 0
    assert rows[-2]['admission']['queue_full_total'] == 0
    if version == 280:
        assert rows[-3]['native']['sqlite'] and rows[-3]['bill_writer']['batch_failures_total'] == 0
    samples = defaultdict(list)
    total = 0
    for item in rows:
        if 'phase' in item:
            phase = re.sub('^round[0-9]+-', '', item['phase'])
            assert item['http'] == ({'400': 90, '200': 10} if phase == 'race' else {'200': 100})
            samples[phase].append(item['latency']['p95_ms'])
            total += sum(item['http'].values())
    assert total == 1200
    balances = [r for r in rows if 'verified_invoices' in r][-1]
    assert balances['verified_invoices'] == 230 and balances['lines'] == 450
    assert balances['health'] == 'ok'
    return {k: median(v) for k, v in samples.items()}, balances, rows[-1]['peak_rss_mib']


if __name__ == '__main__':
    expected = None
    for delay in (0, 10):
        data = {}
        for version in (274, 280):
            runs = [check_run(version, delay, n) for n in range(1, 4)]
            for _, balances, _ in runs:
                expected = expected or balances
                assert balances == expected
            data[version] = {k: median(run[0][k] for run in runs) for k in runs[0][0]}
            print(delay, version, 'max RSS MiB', max(run[2] for run in runs))
        for k, before in data[274].items():
            after = data[280][k]
            print(f'{delay:2} {k:35} {before:8.2f} {after:8.2f} {100 * (after / before - 1):6.1f}%')
    print('All balances identical', expected)
