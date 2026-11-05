"""Read-only GitHub evidence: pinned sources and dated, retained-star counts."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
REPOS = ['microsoft/qlib', 'microsoft/RD-Agent', 'HKUDS/Vibe-Trading',
         'TauricResearch/TradingAgents', 'hsliuping/TradingAgents-CN',
         'QuantaAlpha/QuantaAlpha', 'qusong0627/QuantMind',
         'rootSunc/CNEquity', 'simonlin1212/a-stock-data']


def api(endpoint, accept=None):
    args = ['gh', 'api', endpoint]
    if accept:
        args += ['-H', 'Accept: '+accept]
    result = subprocess.run(args, capture_output=True, text=True, timeout=45)
    if result.returncode:
        raise RuntimeError(result.stderr[:350])
    return json.loads(result.stdout)


def retained_since(total, page, cutoff):
    """Binary search currently listed stars; NOT net growth (unstar history absent)."""
    lo, hi = 0, total
    while lo < hi:
        mid = (lo+hi)//2
        rows = page(mid//100+1)
        item = mid % 100
        if item >= len(rows):
            raise ValueError('Star list shifted during pagination; retry separately')
        if rows[item]['starred_at'] < cutoff:
            lo = mid+1
        else:
            hi = mid
    return total-lo


def scan(repo, out, now):
    folder = out/repo.replace('/', '__')
    folder.mkdir(parents=True, exist_ok=True)
    try:
        meta = api('repos/'+repo)
        head = api('repos/'+repo+'/commits/'+meta['default_branch'])['sha']
        tree = api(f'repos/{repo}/git/trees/{head}?recursive=1')
        (folder/'tree.json').write_text(json.dumps(tree, ensure_ascii=False))
        paths = [x['path'] for x in tree.get('tree', []) if x['type'] == 'blob']
        for file in [x for x in paths if x.lower() in
                     ['readme.md', 'readme_cn.md', 'readme_zh.md', 'license', 'license.md']]:
            obj = api(f'repos/{repo}/contents/{file}?ref={head}')
            (folder/file.replace('/', '__')).write_bytes(base64.b64decode(obj['content']))
        cache = {}

        def page(n):
            if n not in cache:
                cache[n] = api(f'repos/{repo}/stargazers?per_page=100&page={n}',
                               'application/vnd.github.star+json')
            return cache[n]

        stars = {}
        try:
            for days in [7, 30, 60]:
                cutoff = (now-timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
                stars[f'retained_stars_last_{days}d'] = retained_since(meta['stargazers_count'], page, cutoff)
        except (RuntimeError, ValueError) as error:
            stars['count_error'] = str(error)
        (folder/'star_pages.json').write_text(json.dumps(cache, ensure_ascii=False))
        result = {k:meta.get(k) for k in ['full_name', 'html_url', 'description',
                  'stargazers_count', 'created_at', 'pushed_at', 'default_branch', 'license']}
        result.update(commit=head, star_activity=stars, tree_truncated=tree.get('truncated'),
                      source_cache=str(folder.relative_to(ROOT)), files=len(paths))
        (folder/'metadata.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
        return result
    except Exception as error:
        return dict(full_name=repo, error=str(error))


def run():
    now = datetime.now(timezone.utc)
    out = ROOT/'data_research/asr_v5_discovery'
    out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(lambda repo: scan(repo, out, now), REPOS))
    summary = dict(queried_at=now.isoformat(),
                   growth_definition='Remaining listed stars dated within interval, NOT net star growth; pagination is not atomic',
                   stars_are_performance_evidence=False, repositories=rows)
    (out/'github_evidence.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    for row in rows:
        print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    run()
