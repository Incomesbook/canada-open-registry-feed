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
def main():
    old=json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else {}
    prior=old.get('sources',{})
    result={'schema':1,'sources':{k:fetch(url,fields,k,prior.get(k,{})) for k,url,fields in [('OSFI',OSFI,FIELDS),('AMF-QC',QC,QFIELDS)]}}
    fd,tmp=tempfile.mkstemp(dir=ROOT)
    with os.fdopen(fd,'w',encoding='utf-8') as f:
        json.dump(result,f,ensure_ascii=True,separators=(',',':'),allow_nan=False); f.write('\n'); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,OUT)
    for k,s in result['sources'].items(): print(k,s['status'],len(s.get('rows',[])),s.get('referenceYears'))
    return int(any(s['status']!='ok' for s in result['sources'].values()))
if __name__=='__main__': raise SystemExit(main())
