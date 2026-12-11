"""Independent permitted Canadian open-data adapters. No tax decision authority."""
import csv, io, json, hashlib, urllib.request, urllib.parse, datetime, re, xml.etree.ElementTree as ET, concurrent.futures
CKAN='https://open.canada.ca/data/api/3/action/package_show?id='
DATASETS={'gst_hst':('5584a2cf-12af-4b2d-aff5-418410cf5375','ca-ogl-lgo'),'ontario_personal_tax':('6e252f87-6578-4929-a4f0-21b6fc0bfe4f','on-oglo'),'federal_laws_bulk':('ff56de85-f8b9-4719-8dff-ecf362adf0af','ca-ogl-lgo'),'federal_laws_index':('eb0dee21-9123-4d0d-b11d-0763fa1fb403','ca-ogl-lgo')}
LAW_INDEX='https://laws-lois.justice.gc.ca/eng/XML/Legis.xml'
REGIONS=set('AB BC MB NB NL NS NT NU ON PE QC SK YT'.split())
FREE_API='https://api.github.com/repos/nextlogicofficial/canada-tax-rates/'
FREE_RAW='https://raw.githubusercontent.com/nextlogicofficial/canada-tax-rates/'
def digest(raw):return hashlib.sha256(raw).hexdigest()
def state(previous,now,fetch):
    attempted=now()
    try:return dict(fetch(),status='ok',attempted=attempted,checked=now(),production_eligible=False)
    except Exception as e:return dict(previous,status='error',attempted=attempted,error=type(e).__name__+((': '+str(e)) if type(e) is ValueError else ''),production_eligible=False)
def metadata(key,previous,checked,now):
    ident,license_id=DATASETS[key]
    def fetch():
        raw=checked(CKAN+ident);j=json.loads(raw)
        if j.get('success') is not True:raise ValueError('CKAN unsuccessful')
        d=j['result']
        if d['id']!=ident or d['license_id']!=license_id:raise ValueError('dataset identity/licence changed')
        resources=[]
        for r in d['resources']:
            u=r['url'];p=urllib.parse.urlsplit(u)
            if p.scheme not in ('http','https') or p.username or p.password:raise ValueError('resource URL')
            # Metadata only; do not fetch resource URLs automatically unless a separate adapter is reviewed.
            resources.append({k:r.get(k) for k in ('id','name','format','url','last_modified')})
        if not resources or len(resources)>1000:raise ValueError('resource inventory')
        return dict(dataset_id=ident,title=d['title'],license_id=license_id,license_title=d.get('license_title'),license_url=d.get('license_url'),metadata_modified=d.get('metadata_modified'),source=CKAN+ident,sha256=digest(raw),resources=resources,authority='official open data catalogue; metadata is not current rates')
    return state(previous,now,fetch)
def gst_history(previous,metadata,robots,now,ua):
    def fetch():
        if metadata.get('status')!='ok':raise ValueError('metadata not current')
        rows=[r for r in metadata['resources'] if r['id']=='e8f2d0c6-ca67-43d3-862b-6267603dacf6' and r['format']=='CSV']
        if len(rows)!=1:raise ValueError('resource changed')
        url=rows[0]['url']
        # Use the documented official resource; only its exact Azure resource redirect is permitted.
        p=urllib.parse.urlsplit(url)
        if p.scheme!='https' or p.hostname!='open.canada.ca' or p.username or p.password or p.query or p.fragment or not p.path.endswith('/resource/e8f2d0c6-ca67-43d3-862b-6267603dacf6/download/rate-table.csv'):raise ValueError('resource URL changed')
        if not robots(url):raise ValueError('robots denied')
        class Guard(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,req,fp,code,msg,headers,newurl):
                u=urllib.parse.urlsplit(newurl)
                if u.scheme!='https' or u.hostname!='opencanada.blob.core.windows.net' or u.path!='/opengovprod/resources/e8f2d0c6-ca67-43d3-862b-6267603dacf6/rate-table.csv' or u.username or u.password:raise ValueError('unexpected redirect')
                return super().redirect_request(req,fp,code,msg,headers,newurl)
        with urllib.request.build_opener(Guard()).open(urllib.request.Request(url,headers={'User-Agent':ua,'Accept':'text/csv'}),timeout=20) as response:raw=response.read(100001)
        if len(raw)>100000:raise ValueError('size limit')
        rd=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
        fields=['JRSD_CD']+[f'VPR{i}_{t}' for i in range(1,5) for t in ('HST','PST')]
        if rd.fieldnames!=fields:raise ValueError('GST historical CSV schema')
        rows=list(rd)
        if len(rows)!=13 or {r['JRSD_CD'] for r in rows}!=REGIONS:raise ValueError('region coverage')
        if any(None in r or any(not re.fullmatch(r'(?:0|[1-9][0-9]?)(?:\.[0-9]+)?%',r.get(k,'') or '') for k in fields[1:]) for r in rows):raise ValueError('invalid historical rate')
        return dict(source=url,sha256=digest(raw),rows=rows,license='OGL-Canada',attribution='Canada Revenue Agency, Open Government Licence – Canada',scope='published GST/HST historical table 2013–2025; VPR columns retained exactly; PST columns are not comprehensive provincial sales taxes',authority='official historical reference only')
    return state(previous,now,fetch)
def legis_index(previous,meta,checked,now):
    def fetch():
        if meta.get('status')!='ok':raise ValueError('official metadata not current')
        if not any(r['url']==LAW_INDEX and r['format'].upper()=='XML' for r in meta['resources']):raise ValueError('XML resource changed')
        raw=checked(LAW_INDEX,8000000)
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('unsafe XML')
        root=ET.fromstring(raw)
        if root.tag!='ActsRegsList':raise ValueError('XML schema')
        rows=[];seen=set()
        for name,tag,kind in [('Acts','Act','act'),('Regulations','Regulation','regulation')]:
            group=root.find(name)
            if group is None or len(group)<100:raise ValueError('missing law group')
            for x in group:
                if x.tag!=tag:raise ValueError('unexpected XML element')
                ident=x.findtext('UniqueId');lang=x.findtext('Language');title=x.findtext('Title');date=x.findtext('CurrentToDate')
                url=x.findtext('LinkToXML')
                if not ident or lang not in ('eng','fra') or not title or len(title)>2000 or not date or not url:raise ValueError('missing law identity')
                datetime.date.fromisoformat(date);u=urllib.parse.urlsplit(url)
                if u.hostname!='laws-lois.justice.gc.ca' or u.scheme not in ('http','https') or u.username or u.password or u.query or u.fragment:raise ValueError('law URL')
                key=(kind,ident,lang)
                if key in seen:raise ValueError('duplicate legal key')
                seen.add(key);rows.append(dict(kind=kind,id=ident,language=lang,title=title,current_to=date,xml=url,official_number=x.findtext('OfficialNumber')))
        if len(rows)<10000 or len(rows)<len(previous.get('rows',[]))*.9:raise ValueError('law index coverage loss')
        return dict(source=LAW_INDEX,sha256=digest(raw),rows=rows,license='OGL-Canada',attribution='Department of Justice Canada; official source index, transformed, not an official reproduction',scope='all entries in federal index, including both official languages; not provincial laws or interpreted tax rules',authority='official source catalogue')
    return state(previous,now,fetch)
def freelancer(previous,checked,now):
    def fetch():
        sha=json.loads(checked(FREE_API+'commits/main'))['sha']
        if not re.fullmatch('[a-f0-9]{40}',sha):raise ValueError('commit')
        base=FREE_RAW+sha+'/'
        license_text=checked(base+'LICENSE').decode('utf-8')
        if 'Creative Commons Attribution 4.0 International' not in license_text or 'https://freelancertax.ca' not in license_text:raise ValueError('licence changed')
        raw=checked(base+'data/v1/index.json');idx=json.loads(raw)
        if idx['publisher']!='https://freelancertax.ca' or idx['license']['name']!='CC BY 4.0' or idx['name']!='canada-tax-rates':raise ValueError('index identity/licence')
        datetime.date.fromisoformat(idx['generated'])
        files=idx['files'];names=[f['file'] for f in files]
        if len(names)!=len(set(names)) or not 6<=len(names)<=100 or any(not re.fullmatch(r'/data/v1/[a-z0-9-]+\.json',n) for n in names):raise ValueError('file inventory')
        if not {f['file'] for f in previous.get('files',[])}.issubset(names):raise ValueError('file removed')
        if previous.get('commit')==sha and previous.get('files'):return {k:v for k,v in previous.items() if k not in ('status','attempted','checked','error')}
        results=[]
        for f in files:
            u=base+f['file'].lstrip('/');b=checked(u);d=json.loads(b)
            m=d['_meta']
            if m['license']['name']!='CC BY 4.0' or not m['source'].startswith('https://freelancertax.ca') or m['figures_verified']!=f['figures_verified'] or 'data' not in d:raise ValueError('dataset identity/provenance')
            datetime.date.fromisoformat(m['figures_verified'])
            results.append(dict(file=f['file'],source=u,sha256=digest(b),figures_verified=m['figures_verified'],data=d))
        return dict(commit=sha,index_sha256=digest(raw),files=results,license='CC-BY-4.0',attribution='freelancertax.ca (https://freelancertax.ca), CC BY 4.0',source=FREE_RAW+sha+'/data/v1/index.json',authority='supplementary estimates; not verified legal authority')
    return state(previous,now,fetch)
def law_repo_inventory(previous,checked,now):
    def fetch():
        api='https://api.github.com/repos/justicecanada/laws-lois-xml/'
        sha=json.loads(checked(api+'commits/main'))['sha']
        if not re.fullmatch('[0-9a-f]{40}',sha):raise ValueError('law commit')
        license_text=checked('https://raw.githubusercontent.com/justicecanada/laws-lois-xml/'+sha+'/LICENSE.md').decode('utf-8')
        if 'Open Government Licence - Canada' not in license_text or 'Government of Canada' not in license_text:raise ValueError('law repository licence')
        if previous.get('commit')==sha and previous.get('rows'):return {k:v for k,v in previous.items() if k not in ('status','attempted','checked','error')}
        raw=checked(api+'git/trees/'+sha+'?recursive=1',8000000);j=json.loads(raw)
        if j['truncated'] is not False:raise ValueError('truncated law inventory')
        prefixes=('eng/acts/','eng/regulations/','fra/lois/','fra/reglements/')
        rows=[]
        for x in j['tree']:
            if x['type']!='blob' or not x['path'].startswith(prefixes) or not x['path'].endswith('.xml'):continue
            if not re.fullmatch('[0-9a-f]{40}',x['sha']) or not isinstance(x['size'],int) or x['size']<1:raise ValueError('invalid law blob')
            rows.append({k:x[k] for k in ('path','sha','size')})
        if len(rows)<10000 or len({r['path'] for r in rows})!=len(rows) or len(rows)<len(previous.get('rows',[]))*.9:raise ValueError('law inventory coverage')
        return dict(source='https://github.com/justicecanada/laws-lois-xml',commit=sha,sha256=digest(raw),rows=rows,license='OGL-Canada',attribution='Department of Justice Canada, Open Government Licence – Canada',scope='complete current English/French XML blob inventory in the four consolidated-law folders; not legal interpretation or provincial law',authority='official open repository')
    return state(previous,now,fetch)
def refresh(previous,checked,robots,now,ua):
    old=previous or {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs={k:pool.submit(metadata,k,old.get(k,{}),checked,now) for k in DATASETS}
        f=pool.submit(freelancer,old.get('freelancer',{}),checked,now)
        mirror=pool.submit(law_repo_inventory,old.get('law_repo',{}),checked,now)
        results={k:v.result() for k,v in jobs.items()}
        gst=pool.submit(gst_history,old.get('gst_history',{}),results['gst_hst'],robots,now,ua)
        laws=pool.submit(legis_index,old.get('law_index',{}),results['federal_laws_index'],checked,now)
        results.update(freelancer=f.result(),gst_history=gst.result(),law_index=laws.result(),law_repo=mirror.result())
    return results
