"""Unchanged statistics, admitting only independently audited suspension streams."""
import argparse
from unittest.mock import patch

import asr_four_model_statistics_v90 as frozen
import asr_four_model_gate_v124 as gate


def run(context_protocol):
    with patch.object(frozen, 'gate', gate):
        return frozen.run(context_protocol)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('context_protocol')
    print(run(parser.parse_args().context_protocol).relative_to(frozen.ROOT))
