"""Canada tax evidence feed: no credentials, no paid API, no production tax activation."""
import csv, io, json, hashlib, pathlib, urllib.request, urllib.parse, urllib.robotparser, urllib.error, datetime, tempfile, os, re, concurrent.futures, decimal, sys
ROOT=pathlib.Path(__file__).resolve().parent
OUT=ROOT/'tax_snapshot.json'
CAT=ROOT/'tax_sources.json'
UA='CanadaOpenRegistryFeed/1.0'
REGIONS='ab bc mb nb nl ns nt nu on pe qc sk yt'.split()
BASE='https://raw.githubusercontent.com/itmarkerz/calcbloc-data/'
API='https://api.github.com/repos/itmarkerz/calcbloc-data/'
LIMIT=2000000
FIELDS='country country_name region_code region_name currency tax_year is_current_year section_id section group label from to rate value unit basis note effective_from effective_to status source_title source_url retrieved_at page_url'.split()
def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kw): raise ValueError('redirect not approved')
OPENER=urllib.request.build_opener(NoRedirect())
def request(url,limit=LIMIT):
    p=urllib.parse.urlsplit(url)
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443): raise ValueError('URL policy')
    with OPENER.open(urllib.request.Request(url,headers={'User-Agent':UA,'Accept':'*/*'}),timeout=15) as r:
        data=r.read(limit+1)
        if len(data)>limit: raise ValueError('size limit')
        return data
def robots(url):
    p=urllib.parse.urlsplit(url)
    robot_url=p.scheme+'://'+p.netloc+'/robots.txt'
    rp=urllib.robotparser.RobotFileParser(robot_url)
    try: rp.parse(request(robot_url,250000).decode('utf-8','replace').splitlines())
    except urllib.error.HTTPError as e:
        if e.code==404: return True
        raise
    return rp.can_fetch(UA,url)
def checked(url):
    if not robots(url): raise ValueError('robots denied')
    return request(url)
def api(path): return json.loads(checked(API+path))
def valid_rows(raw,year,region):
    rd=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    if rd.fieldnames!=FIELDS: raise ValueError('unexpected CSV schema')
    rows=list(rd)
    if not 1<=len(rows)<=3000: raise ValueError('row count')
    for r in rows:
        if None in r or any(v is None or len(v)>12000 for v in r.values()): raise ValueError('malformed row')
        if r['country']!='canada' or r['currency']!='CAD' or r['tax_year']!=str(year) or r['region_code']!=region: raise ValueError('scope')
        if not r['section_id'] or not r['source_title'] or not r['source_url'].startswith('https://'): raise ValueError('provenance')
        if r['status'] not in ('verified','under_review','not_applicable','estimated','provisional'): raise ValueError('unknown status')
        for k in ('from','to','rate','value'):
            if r[k] and not (k=='value' and r['unit']=='text'):
                try: d=decimal.Decimal(r[k])
                except decimal.InvalidOperation: raise ValueError('numeric')
                if not d.is_finite(): raise ValueError('nonfinite')
        for k in ('effective_from','effective_to','retrieved_at'):
            if r[k]: datetime.date.fromisoformat(r[k])
    return rows
def calcbloc(previous):
    attempted=now()
    try:
        if api('license').get('license',{}).get('spdx_id')!='CC-BY-4.0': raise ValueError('license changed')
        sha=api('commits/main')['sha']
        if not re.fullmatch('[0-9a-f]{40}',sha): raise ValueError('commit')
        listing=api('contents/dist/csv/canada?ref='+sha)
        years=sorted(int(x['name'][:4]) for x in listing if x['type']=='file' and re.fullmatch(r'20[0-9]{2}\.csv',x['name']))
        if not years or len(years)>10: raise ValueError('year inventory')
        if not set(previous.get('years',[])).issubset(years): raise ValueError('year removed')
        # Snapshot is tied to one immutable upstream commit; no mixed versions.
        if previous.get('commit')==sha and previous.get('tables'):
            return dict(previous,status='ok',attempted=attempted,checked=now(),error=None)
        tasks=[(y,r) for y in years for r in ['']+REGIONS]
        def fetch(t):
            y,r=t
            url=BASE+sha+'/dist/csv/canada/'+str(y)+('/'+r if r else '')+'.csv'
            raw=checked(url); rows=valid_rows(raw,y,r)
            return dict(year=y,region=r.upper() or 'FED',url=url,sha256=hashlib.sha256(raw).hexdigest(),rows=rows)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool: tables=list(pool.map(fetch,tasks))
        old={(t['year'],t['region']):len(t['rows']) for t in previous.get('tables',[])}
        if any(len(t['rows'])<old.get((t['year'],t['region']),0)*.8 for t in tables): raise ValueError('unexpected coverage loss')
        return dict(status='ok',attempted=attempted,checked=now(),commit=sha,years=years,tables=tables,license='CC-BY-4.0',license_url='https://creativecommons.org/licenses/by/4.0/',attribution='Data by CalcBloc (https://calcbloc.com), CC BY 4.0',authority='supplementary; publisher status is not independent legal verification',production_eligible=False)
    except Exception as e:
        # Never log URLs, response bodies, or credential-bearing errors.
        return dict(previous,status='error',attempted=attempted,error=type(e).__name__+': '+str(e) if type(e) is ValueError else type(e).__name__,production_eligible=False)
def main():
    catalog=json.loads(CAT.read_text(encoding='utf-8'))
    if catalog.get('schema')!=1 or len({r['id'] for r in catalog['sources']})!=len(catalog['sources']): raise ValueError('catalog')
    previous=json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else {}
    state=calcbloc(previous.get('calcbloc',{}))
    out=dict(schema=1,checked=now(),source_count=len(catalog['sources']),production_eligible=False,calcbloc=state)
    with tempfile.NamedTemporaryFile(dir=ROOT,delete=False,mode='w',encoding='utf-8',newline='\n') as f:
        path=f.name; json.dump(out,f,ensure_ascii=False,separators=(',',':')); f.write('\n')
    os.replace(path,OUT)
    print(json.dumps(dict(status=state['status'],years=state.get('years',[]),tables=len(state.get('tables',[])),rows=sum(len(t['rows']) for t in state.get('tables',[])),error=state.get('error'))))
    return 0 if state['status']=='ok' else 1
if __name__=='__main__': sys.exit(main())
