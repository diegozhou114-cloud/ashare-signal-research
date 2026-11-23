"""Use the sealed v24 file/sha256 aliases without changing its original metadata."""
import sys

import record_complete_rights_v118 as prior

original_read = prior.read


def read(path):
    value = original_read(path)
    if path == 'reports_v3/asr_v24/documents.json':
        return [dict(row, source_sha256=row.get('source_sha256') or row.get('sha256'))
                for row in value]
    return value


if __name__ == '__main__':
    prior.read = read
    prior.run(sys.argv[1])
