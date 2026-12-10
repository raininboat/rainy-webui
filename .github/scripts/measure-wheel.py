"""Measure the wheel build and its descendants in a dedicated Linux cgroup."""

import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time


def counters(path):
    return {key: int(value) for key, value in (line.split() for line in path.read_text().splitlines())}


def sample(scope, started):
    cpu = counters(scope / 'cpu.stat')
    memory = counters(scope / 'memory.stat')
    return {
        'timestamp_utc': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
        'elapsed_seconds': round(time.monotonic() - started, 6),
        'cpu_usage_usec': cpu['usage_usec'],
        'cpu_user_usec': cpu['user_usec'],
        'cpu_system_usec': cpu['system_usec'],
        'memory_current_bytes': int((scope / 'memory.current').read_text()),
        'memory_peak_bytes': int((scope / 'memory.peak').read_text()),
        'memory_anon_bytes': memory['anon'],
        'memory_file_bytes': memory['file'],
        'memory_swap_bytes': int((scope / 'memory.swap.current').read_text()),
    }


def measure(scope, output, wheel_dir):
    output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    first = sample(scope, started)
    previous = first
    peak_memory_sample = first
    peak_cpu_cores = 0
    peak_anon = first['memory_anon_bytes']
    peak_file = first['memory_file_bytes']
    peak_swap = first['memory_swap_bytes']
    last_update = 0

    with (output / 'samples.csv').open('w', newline='') as samples:
        writer = csv.DictWriter(samples, fieldnames=first.keys())
        writer.writeheader()
        writer.writerow(first)
        samples.flush()
        with subprocess.Popen([sys.executable, '-m', 'build', '--wheel', '--outdir', str(wheel_dir)]) as build:
            while True:
                try:
                    result = build.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    result = None
                current = sample(scope, started)
                writer.writerow(current)
                samples.flush()
                interval = current['elapsed_seconds'] - previous['elapsed_seconds']
                cpu_cores = (current['cpu_usage_usec'] - previous['cpu_usage_usec']) / 1_000_000 / interval
                if interval >= 0.9:
                    peak_cpu_cores = max(peak_cpu_cores, cpu_cores)
                if current['memory_peak_bytes'] > peak_memory_sample['memory_peak_bytes']:
                    peak_memory_sample = current
                peak_anon = max(peak_anon, current['memory_anon_bytes'])
                peak_file = max(peak_file, current['memory_file_bytes'])
                peak_swap = max(peak_swap, current['memory_swap_bytes'])
                if current['elapsed_seconds'] - last_update >= 15:
                    print(
                        f'[build resources] {current["elapsed_seconds"]:.0f}s, '
                        f'{cpu_cores:.2f} CPU cores, '
                        f'{current["memory_current_bytes"] / 2**30:.2f} GiB current, '
                        f'{current["memory_peak_bytes"] / 2**30:.2f} GiB peak',
                        flush=True,
                    )
                    last_update = current['elapsed_seconds']
                previous = current
                if result is not None:
                    break

    memory_info = dict(line.split(':', 1) for line in Path('/proc/meminfo').read_text().splitlines())
    elapsed = current['elapsed_seconds'] - first['elapsed_seconds']
    usage = (current['cpu_usage_usec'] - first['cpu_usage_usec']) / 1_000_000
    summary = {
        'source_commit': os.environ.get('APP_BUILD_HASH'),
        'kernel': platform.release(),
        'runner_cpu_count': len(os.sched_getaffinity(0)),
        'runner_memory_kib': int(memory_info['MemTotal'].split()[0]),
        'runner_swap_kib': int(memory_info['SwapTotal'].split()[0]),
        'wall_seconds': round(elapsed, 3),
        'cpu_seconds': round(usage, 3),
        'cpu_user_seconds': round((current['cpu_user_usec'] - first['cpu_user_usec']) / 1_000_000, 3),
        'cpu_system_seconds': round((current['cpu_system_usec'] - first['cpu_system_usec']) / 1_000_000, 3),
        'average_cpu_cores': round(usage / elapsed, 3),
        'peak_sampled_cpu_cores': round(peak_cpu_cores, 3),
        'memory_peak_bytes': current['memory_peak_bytes'],
        'memory_peak_detected_at_utc': peak_memory_sample['timestamp_utc'],
        'peak_sampled_anon_bytes': peak_anon,
        'peak_sampled_file_bytes': peak_file,
        'peak_sampled_swap_bytes': peak_swap,
        'memory_events': counters(scope / 'memory.events'),
        'build_returncode': result,
    }
    (output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('BUILD_RESOURCE_SUMMARY ' + json.dumps(summary, separators=(',', ':')), flush=True)
    return result if result >= 0 else 128 - result


if __name__ == '__main__':
    hierarchy, _, group = Path('/proc/self/cgroup').read_text().strip().partition('::')
    scope = Path('/sys/fs/cgroup') / group.lstrip('/')
    if hierarchy != '0' or not scope.name.startswith('rainy-wheel-') or not scope.name.endswith('.scope'):
        sys.exit('Wheel measurements require a dedicated cgroup v2 scope.')
    sys.exit(measure(scope, Path(sys.argv[1]), Path(sys.argv[2])))
