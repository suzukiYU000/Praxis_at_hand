"""Bounded, non-identifying measurements from native clients (not input logs)."""
import math
from statistics import median
from typing import Any


def measurement(message: dict[str, Any]) -> dict[str, Any] | None:
    source = message.get('source')
    phase = message.get('phase')
    samples = message.get('samples_ms')
    if source not in {'iphone', 'watch', 'watch_direct', 'watch_server', 'watch_input_period', 'route'} or phase not in {'baseline', 'optimized', 'live'}:
        return None
    if not isinstance(samples, list) or not 1 <= len(samples) <= 128:
        return None
    if any(isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x) or not 0 <= x <= 30000 for x in samples):
        return None
    elapsed = message.get('elapsed_ms', 0)
    if isinstance(elapsed, bool) or not isinstance(elapsed, (float, int)) or not math.isfinite(elapsed) or not 0 <= elapsed <= 120000:
        return None
    ordered = sorted(samples)
    result = {'source': source, 'phase': phase, 'samples_ms': samples,
            'count': len(samples), 'median_ms': median(ordered),
            'p95_ms': ordered[math.ceil(len(samples)*.95)-1],
            'elapsed_ms': elapsed,
            'completed_per_second': len(samples)*1000/elapsed if elapsed else None}
    # Keep only bounded duration series, never URLs, headers or request bodies.
    if source == 'watch_direct' and message.get('request_encoding') in ('body', 'header'):
        result['request_encoding'] = message['request_encoding']
    if source == 'watch_direct' and message.get('network_service') in ('default', 'responsive_data'):
        result['network_service'] = message['network_service']
    timings = message.get('timings_ms')
    if source in {'watch_direct', 'watch_server'} and isinstance(timings, dict):
        accepted = {}
        for name in ('preparation', 'upload', 'response_wait', 'download', 'tls', 'task', 'server', 'body_receive', 'processing'):
            values = timings.get(name)
            if (isinstance(values, list) and 1 <= len(values) <= 128
                    and all(not isinstance(x, bool) and isinstance(x, (int, float))
                            and math.isfinite(x) and 0 <= x <= 30000 for x in values)):
                accepted[name] = values
        if accepted:
            result['timings_ms'] = accepted
    counts = message.get('transport_counts')
    if source == 'watch_direct' and isinstance(counts, dict):
        result['transport_counts'] = {name: value for name in ('proxy', 'reused', 'cellular')
                                      if isinstance(value := counts.get(name), int) and not isinstance(value, bool)
                                      and 0 <= value <= len(samples)}
    return result
