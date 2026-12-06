import csv, io, json, hashlib, pathlib, urllib.request, urllib.parse, datetime, os, tempfile
ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / 'registry.json'
OSFI = 'https://open.canada.ca/data/dataset/b27ec3ef-7338-4e76-a6fd-128339a92df5/resource/945045fa-2de0-47d4-aad2-144d69467824/download/who_we_regulate_fi_eng.csv'
QC = 'https://www.donneesquebec.ca/recherche/dataset/7480fa82-4258-4de8-b410-44adf8cbb916/resource/189a191a-b20a-4d99-a7c0-3faaabae5091/download/amf-listeifaec-donnees.csv'
FIELDS = ['Company Name','Canadian Trade Company Name','FI Industry Name','FI Type Name','FI Group Name']
QFIELDS = ['AnneeReference','NoPersonneMorale','NomCompletPM','NomCharte','NomGroupeFinancier','EstAutoriseRecevoirDepots','TypeAssujettiLoi','SecteurActivite','NumerosDroitsExercice','CodeNomCategorieDroitExercice']
def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def fetch(url, fields, source, previous):
    class Guard(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            u=urllib.parse.urlsplit(newurl)
            permitted=u.scheme=='https' and (u.hostname==urllib.parse.urlsplit(url).hostname or (source=='OSFI' and u.hostname=='opencanada.blob.core.windows.net' and u.path=='/opengovprod/resources/945045fa-2de0-47d4-aad2-144d69467824/who_we_regulate_fi_eng.csv'))
            if not permitted: raise ValueError('unexpected redirect')
            return super().redirect_request(req,fp,code,msg,headers,newurl)
    attempted=now()
    try:
        opener=urllib.request.build_opener(Guard())
        with opener.open(urllib.request.Request(url,headers={'Accept':'text/csv, application/octet-stream','User-Agent':'CanadaOpenRegistryFeed/1.0'}),timeout=35) as r:
            data=r.read(8000001)
            modified=r.headers.get('Last-Modified')
        if len(data)>8000000: raise ValueError('size')
        rd=csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
        if not set(fields).issubset(rd.fieldnames or []): raise ValueError('schema')
        rows=[]
        for row in rd:
            if None in row or any(row.get(k) is None for k in fields): raise ValueError('malformed row')
            if not (row['Company Name'].strip() or row['Canadian Trade Company Name'].strip()) if source=='OSFI' else not row['NomCompletPM'].strip(): raise ValueError('missing name')
            rows.append({k:row[k] for k in fields})
        if len(rows)<100 or len(rows)<len(previous.get('rows',[]))*.8: raise ValueError('count')
        state=dict(status='ok',checked=attempted,attempted=attempted,url=url,modified=modified,sha256=hashlib.sha256(data).hexdigest(),rows=rows,license='OGL-Canada' if source=='OSFI' else 'CC-BY-4.0')
        if source=='AMF-QC':
            state['referenceYears']=sorted({int(x['AnneeReference']) for x in rows})
        return state
    except Exception as e:
        return dict(previous,status='error',attempted=attempted,url=url,error=type(e).__name__)
VASP='https://vasptracker.com/data/ca/entities.json'
VFIELDS=['name','slug','status','type','legal_names','categories','page','ontario_case_date']
def fetch_vasp(previous):
    attempted=now()
    try:
        with urllib.request.urlopen(urllib.request.Request(VASP,headers={'Accept':'application/json','User-Agent':'CanadaOpenRegistryFeed/1.0'}),timeout=30) as r:
            if r.geturl()!=VASP: raise ValueError('redirect')
            raw=r.read(1000001)
        if len(raw)>1000000: raise ValueError('size')
        j=json.loads(raw)
        if j.get('license')!='CC BY 4.0' or j.get('attribution')!='VASP Tracker (vasptracker.com)' or not isinstance(j.get('generated_at'),str): raise ValueError('license/schema')
        datetime.datetime.fromisoformat(j['generated_at'])
        rows=j['data']
        if not 10<=len(rows)<=1000 or len(rows)<len(previous.get('rows',[]))*.8: raise ValueError('count')
        if any(not all(isinstance(x.get(k),str) and len(x[k])<=16000 for k in VFIELDS) or not x['name'].strip() or not x['slug'].strip() or not x['page'].startswith('https://vasptracker.com/') for x in rows): raise ValueError('row')
        if len({x['slug'] for x in rows})!=len(rows): raise ValueError('duplicate slug')
        return dict(status='ok',checked=attempted,attempted=attempted,url=VASP,sha256=hashlib.sha256(raw).hexdigest(),rows=[{k:x[k] for k in VFIELDS} for x in rows],license='CC-BY-4.0',attribution=j['attribution'],generatedAt=j['generated_at'],scope='Ontario OSC and related Canadian enforcement; supplementary, not national CSA')
    except Exception as e:
        return dict(previous,status='error',attempted=attempted,url=VASP,error=type(e).__name__)

FINTRAC='https://fintrac-canafe.canada.ca/msb-esm/reg-eng.csv'
def fetch_fintrac(previous):
    import re, collections
    attempted=now()
    try:
        path=os.environ.get('FINTRAC_CSV')
        if not path: raise ValueError('download unavailable')
        raw=pathlib.Path(path).read_bytes()
        if not 100000<=len(raw)<=8000000: raise ValueError('size')
        rd=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
        fields=['Organization Names (Legal and Operating)','MSB Registration Number','MSB Registration Status','Services Offered','MSB Registration Expiry Date','Foreign MSB Indicator']
        if not set(fields).issubset(rd.fieldnames or []): raise ValueError('schema')
        rows=[]; counts=collections.Counter(); total=0
        for r in rd:
            if None in r or any(r.get(k) is None for k in fields): raise ValueError('malformed row')
            total+=1
            status=r[fields[2]].strip()
            if status not in ('Registered','Expired','Ceased','Revoked'): raise ValueError('status')
            counts[status]+=1
            m=re.search(r'Legal Name:\s*(.*?)(?:,?\s*[\r\n]+\s*Operating Name:|$)',r[fields[0]],re.S|re.I)
            name=m.group(1).strip(' ,\r\n') if m else ''
            if '\n' in name or '\r' in name or not re.search(r'\b(?:incorporated|inc|corporation|corp|limited|ltd|llc|llp|plc|ulc|lt[ée]e|limit[ée]e|gmbh)\.?\Z',name,re.I): continue
            row=dict(zip(['name','registration','status','services','expiry','foreign'],[name,r[fields[1]].strip(),status,r[fields[3]].strip(),r[fields[4]].strip(),r[fields[5]].strip()]))
            if not row['registration'] or any(len(v)>16000 for v in row.values()): raise ValueError('row')
            rows.append(row)
        if total<1000 or len(rows)<1000 or total<previous.get('totalRows',0)*.8 or len(rows)<len(previous.get('rows',[]))*.8: raise ValueError('count')
        return dict(status='ok',checked=attempted,attempted=attempted,url=FINTRAC,modified=os.environ.get('FINTRAC_MODIFIED'),sha256=hashlib.sha256(raw).hexdigest(),rows=rows,license='OGL-Canada',totalRows=total,excludedRows=total-len(rows),statusCounts=dict(counts),scope='Corporate legal names only; no address or contact fields; MSB registration not broker authorization')
    except Exception as e:
        return dict(previous,status='error',attempted=attempted,url=FINTRAC,error=type(e).__name__)

def main():
    old=json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else {}
    prior=old.get('sources',{})
    result={'schema':1,'sources':{k:fetch(url,fields,k,prior.get(k,{})) for k,url,fields in [('OSFI',OSFI,FIELDS),('AMF-QC',QC,QFIELDS)]}}
    result['sources']['VASP-ON']=fetch_vasp(prior.get('VASP-ON',{}))
    ft=fetch_fintrac(prior.get('FINTRAC',{}))
    if ft.get('rows'): result['sources']['FINTRAC']=ft
    else: print('FINTRAC',ft['status'],ft.get('error'))
    fd,tmp=tempfile.mkstemp(dir=ROOT)
    with os.fdopen(fd,'w',encoding='utf-8') as f:
        json.dump(result,f,ensure_ascii=True,separators=(',',':'),allow_nan=False); f.write('\n'); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,OUT)
    for k,s in result['sources'].items(): print(k,s['status'],len(s.get('rows',[])),s.get('referenceYears'))
    return int(ft['status']!='ok' or any(s['status']!='ok' for s in result['sources'].values()))
if __name__=='__main__': raise SystemExit(main())
