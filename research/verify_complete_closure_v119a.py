"""Preserve a frozen import-only copy's inherited EOF while checking new files."""
from pathlib import Path
import sys

from verify_complete_closure_v119 import ROOT, read, run


if __name__ == '__main__':
    spec = read(sys.argv[1])
    assert spec['preserved_format_exception'] == 'deferred_sleeve_v119.py:97 inherited blank line at EOF'
    assert 'deferred_sleeve_v119.py' not in spec['whitespace_paths']
    assert (ROOT / 'deferred_sleeve_v119.py').read_bytes() == (ROOT / 'deferred_sleeve_v113.py').read_bytes().replace(b'from physical_replay_v113 import',b'from physical_replay_v119 import')
    run(sys.argv[1])
