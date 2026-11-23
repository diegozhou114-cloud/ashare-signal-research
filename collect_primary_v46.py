"""Collect the preregistered v46 batch with the frozen single-worker transport."""
import collect_primary_v43 as batch

batch.PUB = batch.ROOT/'reports_v3/asr_v46'
batch.DATA = batch.ROOT/'data_research/asr_v46'
batch.SPEC = 'research/asr_v46_primary_batch.json'
batch.REGISTRATION = '7720ad4'


if __name__ == '__main__':
    if (batch.PUB/'collection_summary.json').exists():
        raise FileExistsError('Completed v46 collection exists; preserve it')
    batch.collect()
