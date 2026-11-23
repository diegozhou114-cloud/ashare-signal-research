"""Collect the preregistered v44 batch with the frozen single-worker transport."""
import collect_primary_v43 as batch

batch.PUB = batch.ROOT/'reports_v3/asr_v44'
batch.DATA = batch.ROOT/'data_research/asr_v44'
batch.SPEC = 'research/asr_v44_primary_batch.json'
batch.REGISTRATION = '8b64903'


if __name__ == '__main__':
    if (batch.PUB/'collection_summary.json').exists():
        raise FileExistsError('Completed v44 collection exists; preserve it')
    batch.collect()
