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
# Public requests stay unauthenticated. Never log response bodies or full URLs.
import functools, threading
_RATE_LOCK=threading.Lock()
_RATE_BLOCK={}
_ROBOT_LOCK=threading.Lock()
_ROBOT_ORIGIN_LOCKS={}
def request(url,limit=LIMIT):
    p=urllib.parse.urlsplit(url)
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443): raise ValueError('URL policy')
    host=p.hostname
    with _RATE_LOCK:
        blocked=_RATE_BLOCK.get(host)
    if blocked:raise ValueError('source request deferred for this run: '+blocked)
    try:
        with OPENER.open(urllib.request.Request(url,headers={'User-Agent':UA,'Accept':'*/*'}),timeout=15) as r:
            data=r.read(limit+1)
            if len(data)>limit:raise ValueError('size limit')
            return data
    except urllib.error.HTTPError as e:
        fields=[]
        headers=e.headers or {}
        for k in ('Retry-After','X-RateLimit-Remaining','X-RateLimit-Reset'):
            v=headers.get(k)
            if isinstance(v,str) and re.fullmatch(r'[0-9]{1,12}',v):fields.append(k.lower()+'='+v)
        diagnostic='HTTPError: status='+str(e.code)+' host='+host+(' '+' '.join(fields) if fields else '')
        e.safe_diagnostic=diagnostic
        if e.code==429 or (e.code==403 and (headers.get('X-RateLimit-Remaining')=='0' or headers.get('Retry-After') is not None)):
            with _RATE_LOCK:_RATE_BLOCK[host]=diagnostic
        raise
    except urllib.error.URLError as e:
        e.safe_diagnostic='URLError: host='+host+' reason='+type(e.reason).__name__
        raise
@functools.lru_cache(maxsize=64)
def robot_policy(robot_url):
    rp=urllib.robotparser.RobotFileParser(robot_url)
    try:rp.parse(request(robot_url,250000).decode('utf-8','replace').splitlines())
    except urllib.error.HTTPError as e:
        if e.code!=404:raise
        rp.parse(['User-agent: *','Allow: /'])
    return rp
def robots(url):
    p=urllib.parse.urlsplit(url)
    robot_url=p.scheme+'://'+p.netloc+'/robots.txt'
    with _ROBOT_LOCK:
        lock=_ROBOT_ORIGIN_LOCKS.setdefault(robot_url,threading.Lock())
    with lock:
        return robot_policy(robot_url).can_fetch(UA,url)
def checked(url,limit=LIMIT):
    if not robots(url):raise ValueError('robots denied')
    return request(url,limit)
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
        return dict(previous,status='error',attempted=attempted,error=getattr(e,'safe_diagnostic',type(e).__name__+': '+str(e) if type(e) is ValueError else type(e).__name__),production_eligible=False)
def main():
    catalog=json.loads(CAT.read_text(encoding='utf-8'))
    if catalog.get('schema')!=1 or len({r['id'] for r in catalog['sources']})!=len(catalog['sources']): raise ValueError('catalog')
    previous=json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else {}
    import tax_open_sources
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        calc_job=pool.submit(calcbloc,previous.get('calcbloc',{}))
        other_job=pool.submit(tax_open_sources.refresh,previous.get('open_sources',{}),checked,robots,now,UA)
        state=calc_job.result();other=other_job.result()
    out=dict(schema=1,checked=now(),source_count=len(catalog['sources']),production_eligible=False,calcbloc=state,open_sources=other)
    import tax_change_ledger
    out['change_ledger']=tax_change_ledger.build(previous,out)
    with tempfile.NamedTemporaryFile(dir=ROOT,delete=False,mode='w',encoding='utf-8',newline='\n') as f:
        path=f.name; json.dump(out,f,ensure_ascii=False,separators=(',',':')); f.write('\n')
    os.replace(path,OUT)
    print(json.dumps(dict(status=state['status'],years=state.get('years',[]),tables=len(state.get('tables',[])),rows=sum(len(t['rows']) for t in state.get('tables',[])),error=state.get('error'))))
    print(json.dumps({k:{'status':v['status'],'rows':len(v.get('rows',[])),'files':len(v.get('files',[])),'resources':len(v.get('resources',[])),'error':v.get('error')} for k,v in other.items()}))
    # The official XML index has a separate, explicitly non-equivalent official Git inventory fallback.
    # Its loss remains visible; a working mirror must not hide other source failures.
    required_ok=state['status']=='ok' and all(v['status']=='ok' for k,v in other.items() if k!='law_index')
    print(json.dumps({'required_ok':required_ok,'optional_law_index_status':other['law_index']['status']}))
    return 0 if required_ok else 1
def self_test():
    from unittest.mock import patch
    from email.message import Message
    h=Message();h['X-RateLimit-Remaining']='0';h['X-RateLimit-Reset']='1797037200'
    u='https://api.github.com/repos/example/public'
    err=urllib.error.HTTPError(u,403,'not logged',h,None)
    try:
        with patch.object(OPENER,'open',side_effect=err) as m:
            try:request(u)
            except urllib.error.HTTPError as e:
                assert e.safe_diagnostic=='HTTPError: status=403 host=api.github.com x-ratelimit-remaining=0 x-ratelimit-reset=1797037200'
            else:raise AssertionError('expected HTTPError')
            try:request(u)
            except ValueError as e:assert 'deferred' in str(e)
            else:raise AssertionError('expected host deferral')
            assert m.call_count==1
        with patch(__name__+'.request',return_value=b'User-agent: *\nDisallow: /blocked\n') as m:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                assert list(pool.map(robots,['https://example.com/blocked','https://example.com/public']*4))==[False,True]*4
            assert m.call_count==1
        with patch(__name__+'.request',side_effect=urllib.error.HTTPError('https://example.org/robots.txt',404,'missing',None,None)):
            assert robots('https://example.org/public')
        with patch(__name__+'.request',side_effect=urllib.error.HTTPError('https://example.net/robots.txt',429,'limit',None,None)):
            try:robots('https://example.net/public')
            except urllib.error.HTTPError as e:assert e.code==429
            else:raise AssertionError('robots 429 must fail closed')
        import tax_open_sources
        tax_open_sources.mb_business_guide_self_test()
        tax_open_sources.nt_payroll_self_test()
        tax_open_sources.nu_payroll_self_test()
        tax_open_sources.nl_litr_discovery_self_test()
        tax_open_sources.qc_ramq_bulletin_self_test()
        tax_open_sources.qc_publication_discovery_self_test()
        # Synthetic normalized PDF pages: exact year, table identity, independent HSF band values.
        first='TABLEAU 3 2026 2027 Table d’imposition – Seuil maximal de la première tranche de revenu imposable 54 345 56 055 – Seuil maximal de la deuxième tranche de revenu imposable 108 680 112 105 – Seuil maximal de la troisième tranche de revenu imposable 132 245 136 410 – Montant personnel de base 18 952 19 549 Montant des besoins essentiels reconnus'
        hsf='TABLEAU 3 2026 2027 Seuils de réduction Cotisation de 1 % des particuliers au Fonds des services de santé – Seuil maximal de la première tranche de revenu 18 500 19 085 – Seuil maximal de la deuxième tranche de revenu 64 355 66 380'
        with patch.object(tax_open_sources,'pdf_text',return_value=[first,hsf]):
            rr=tax_open_sources.parse_qc_finance_thresholds(b'%PDF-test',2027,'https://example.org/test.pdf')
            assert [r['individual_hsf']['first_threshold_CAD'] for r in rr]==[18500,19085]
            assert [r['individual_hsf']['second_threshold_CAD'] for r in rr]==[64355,66380]
            assert all(r['individual_hsf']['rate']=='0.01' and r['production_eligible'] is False for r in rr)
            assert [r['basic_personal_amount_CAD'] for r in rr]==[18952,19549]
        for bad in ([first],[first,hsf,hsf],[first,hsf.replace('2026 2027','2025 2026')],[first,hsf.replace('64 355','17 355')]):
            with patch.object(tax_open_sources,'pdf_text',return_value=bad):
                try:tax_open_sources.parse_qc_finance_thresholds(b'%PDF-test',2027,'https://example.org/test.pdf')
                except ValueError:pass
                else:raise AssertionError('QC HSF malformed evidence must fail closed')
        print('PASS safe HTTP diagnostics, host deferral, robots single-flight cache and fail-closed robots')
    finally:
        _RATE_BLOCK.clear()
        robot_policy.cache_clear()
        _ROBOT_ORIGIN_LOCKS.clear()
if __name__=='__main__': sys.exit(self_test() if sys.argv[1:]==['--test'] else main())
