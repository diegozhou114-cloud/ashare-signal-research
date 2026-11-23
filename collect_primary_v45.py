"""Collect the preregistered v45 batch with the frozen single-worker transport."""
import collect_primary_v43 as batch

batch.PUB = batch.ROOT/'reports_v3/asr_v45'
batch.DATA = batch.ROOT/'data_research/asr_v45'
batch.SPEC = 'research/asr_v45_primary_batch.json'
batch.REGISTRATION = 'e8d2b07'


if __name__ == '__main__':
    if (batch.PUB/'collection_summary.json').exists():
        raise FileExistsError('Completed v45 collection exists; preserve it')
    batch.collect()
