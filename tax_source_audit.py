"""Bounded one-time accessibility audit; NOT an API/licence or rate-verification result."""
import json, pathlib, urllib.request, urllib.parse, urllib.error, urllib.robotparser, datetime, concurrent.futures, tempfile, os, collections, time
ROOT=pathlib.Path(__file__).resolve().parent
UA='CanadaOpenRegistryFeed/1.0'
class Guard(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl): return None
OPENER=urllib.request.build_opener(Guard())
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def request(url,method='GET',limit=250000):
    with OPENER.open(urllib.request.Request(url,headers={'User-Agent':UA},method=method),timeout=6) as r:
        return r.status, r.read(limit+1) if method=='GET' else b''
def audit_group(host,items):
    results=[]; rp=urllib.robotparser.RobotFileParser()
    if host=='github.com':
        # Public repository metadata only; source code licence is not a data licence.
        for x in items:
            parts=urllib.parse.urlsplit(x['url']).path.strip('/').split('/')
            out=dict(id=x['id'],url=x['url'],checked=now(),method='public_repository_metadata')
            try:
                if len(parts)!=2:raise ValueError('not a repository root')
                status,data=request('https://api.github.com/repos/'+ '/'.join(parts))
                j=json.loads(data)
                if j.get('private') is not False:raise ValueError('not public')
                out.update(status='reachable',http=status,license_spdx=(j.get('license') or {}).get('spdx_id'),pushed_at=j.get('pushed_at'),archived=j.get('archived'))
            except urllib.error.HTTPError as e:out.update(status='http_error',http=e.code)
            except Exception as e:out.update(status='unverified',error=type(e).__name__)
            results.append(out)
        return results
    allowed=None
    try:
        status,raw=request('https://'+host+'/robots.txt')
        if len(raw)>250000:raise ValueError('robots size')
        rp.parse(raw.decode('utf-8','replace').splitlines());allowed=True
    except urllib.error.HTTPError as e:
        if e.code==404:allowed=True;rp.parse([])
        else:allowed=False;robots_error='HTTP '+str(e.code)
    except Exception as e:allowed=False;robots_error=type(e).__name__
    blocked=None
    for x in items:
        out=dict(id=x['id'],url=x['url'],checked=now(),method='robots_then_head')
        if not allowed:out.update(status='robots_unverified',error=robots_error)
        elif not rp.can_fetch(UA,x['url']):out.update(status='robots_denied')
        elif blocked:out.update(status='host_backoff',reason=blocked)
        else:
            try:
                status,_=request(x['url'],'HEAD')
                out.update(status='reachable',http=status)
            except urllib.error.HTTPError as e:
                out.update(status='redirect' if 300<=e.code<400 else 'http_error',http=e.code)
                if e.code in (403,429):blocked='HTTP '+str(e.code)
            except Exception as e:out.update(status='unverified',error=type(e).__name__)
            time.sleep(.15)
        results.append(out)
    return results
def main():
    c=json.loads((ROOT/'tax_sources.json').read_text(encoding='utf-8'))
    groups=collections.defaultdict(list)
    for x in c['sources']:
        if not x['id'].startswith('src-'):continue
        p=urllib.parse.urlsplit(x['url'])
        if p.scheme!='https' or not p.hostname or p.username or p.password:raise ValueError('source URL')
        groups[p.hostname].append(x)
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results=[r for batch in pool.map(lambda p:audit_group(*p),groups.items()) for r in batch]
    results.sort(key=lambda r:r['id'])
    expected={x['id'] for x in c['sources'] if x['id'].startswith('src-')}
    if len(results)!=len(expected) or {x['id'] for x in results}!=expected:raise ValueError('coverage')
    counts=dict(collections.Counter(x['status'] for x in results))
    report=dict(schema=1,checked=now(),scope='candidate accessibility only; no API/free-tier/licence inference from HTTP status',source_count=len(results),host_count=len(groups),counts=counts,results=results)
    with tempfile.NamedTemporaryFile(dir=ROOT,mode='w',encoding='utf-8',delete=False) as f:
        name=f.name;json.dump(report,f,ensure_ascii=False,indent=2);f.write('\n')
    os.replace(name,ROOT/'tax_source_audit.json')
    print(json.dumps(dict(source_count=len(results),host_count=len(groups),counts=counts)))
if __name__=='__main__':main()
