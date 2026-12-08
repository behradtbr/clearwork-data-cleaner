"""Synthetic streaming benchmark. Run: python -m evals.benchmark"""
import csv
import json
import platform
import resource
import tempfile
import time
from pathlib import Path
from app.cleaning import ColumnRule, Recipe, clean, profile


def main():
    with tempfile.TemporaryDirectory() as directory:
        source, output = Path(directory) / 'large.csv', Path(directory) / 'clean.csv'
        with source.open('w', newline='') as handle:
            writer = csv.writer(handle); writer.writerow(['name', 'email', 'amount', 'id'])
            for i in range(100_000):
                k = i % 50_000
                writer.writerow([f' User   {k} ', f'USER{k}@EXAMPLE.COM ', f'${k:,}.50', f'{k:08d}'])
        start = time.perf_counter(); info = profile(source); profile_seconds = time.perf_counter() - start
        start = time.perf_counter()
        report = clean(source, output, Recipe(columns=[ColumnRule(column='name', collapse_spaces=True), ColumnRule(column='email', case='lower'), ColumnRule(column='amount', kind='number')], deduplicate=True))
        elapsed = time.perf_counter() - start
        assert info['rows'] == 100_000 and report['output_rows'] == 50_000 and report['duplicates_removed'] == 50_000
        result = {'workload': '100000 rows / 4 columns / 50% duplicates; synthetic', 'python': platform.python_version(), 'input_bytes': source.stat().st_size, 'profile_seconds': round(profile_seconds, 4), 'clean_seconds': round(elapsed, 4), 'clean_rows_per_second': round(100000 / elapsed), 'process_peak_rss_mib': round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2), 'output_rows': report['output_rows'], 'duplicates_removed': report['duplicates_removed'], 'output_sha256': report['output_sha256']}
        Path('docs/benchmark-results.json').write_text(json.dumps(result, indent=2) + '\n'); print(json.dumps(result, indent=2))


if __name__ == '__main__': main()
