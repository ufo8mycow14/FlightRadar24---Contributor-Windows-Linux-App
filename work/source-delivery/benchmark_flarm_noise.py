"""Run the FLARM DSP on one second of white IQ noise."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('helper', type=Path)
    parser.add_argument('--start-utc-us', type=int, default=1_796_500_000_405_000)
    args = parser.parse_args()
    if not args.helper.is_file():
        parser.error('helper executable does not exist')

    # One second at 1 Msps, unsigned interleaved I/Q (two bytes/complex sample).
    with tempfile.TemporaryDirectory(prefix='flarm-noise-') as temporary:
        noise = Path(temporary) / 'one-second-u8-iq.bin'
        noise.write_bytes(os.urandom(2_000_000))
        command = [
            str(args.helper), '--replay-iq', str(noise), '--demod-binary',
            '--center-hz', '917000000', '--sample-rate', '1000000',
            '--start-utc-us', str(args.start_utc_us),
        ]
        before = time.perf_counter()
        result = subprocess.run(command, capture_output=True, check=False)
        elapsed = time.perf_counter() - before
        if result.returncode != 0:
            raise SystemExit(result.stderr.decode('utf-8', 'replace'))
        if result.stdout != b'END1' + args.start_utc_us.to_bytes(8, 'little'):
            raise SystemExit('noise replay emitted an unexpected frame or marker')
        print(f'samples=1000000 iq_bytes=2000000 elapsed_seconds={elapsed:.6f} '
              f'real_time_ratio={elapsed:.6f} frames=0 exit={result.returncode}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
