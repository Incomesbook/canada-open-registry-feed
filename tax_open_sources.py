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
    except Exception as e:return dict(previous,status='error',attempted=attempted,error=getattr(e,'safe_diagnostic',type(e).__name__+((': '+str(e)) if type(e) is ValueError else '')),production_eligible=False)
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
def ontario_workbooks(previous,meta,checked,now):
    """Official XLSX content only; no authors, workbook private paths, macros, or external links."""
    import zipfile,posixpath
    ns={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    relns='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
    def xml(z,name):
        b=z.read(name)
        if b'<!DOCTYPE' in b.upper() or b'<!ENTITY' in b.upper():raise ValueError('unsafe workbook XML')
        return ET.fromstring(b)
    def parse(raw):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            files=z.infolist()
            if len(files)>500 or sum(f.file_size for f in files)>12000000 or any(f.file_size>5000000 for f in files):raise ValueError('workbook size limit')
            names=set(z.namelist())
            if len(names)!=len(files):raise ValueError('duplicate ZIP members')
            strings=[''.join(t.text or '' for t in x.findall('.//s:t',ns)) for x in xml(z,'xl/sharedStrings.xml').findall('s:si',ns)] if 'xl/sharedStrings.xml' in names else []
            styles=xml(z,'xl/styles.xml')
            custom={x.attrib['numFmtId']:x.attrib['formatCode'] for x in styles.findall('s:numFmts/s:numFmt',ns)}
            formats=[x.attrib.get('numFmtId','0') for x in styles.findall('s:cellXfs/s:xf',ns)]
            rels={x.attrib['Id']:x.attrib['Target'] for x in xml(z,'xl/_rels/workbook.xml.rels') if x.attrib.get('TargetMode')!='External' and x.attrib.get('Type','').endswith('/worksheet')}
            sheets=[];total=0
            for x in xml(z,'xl/workbook.xml').findall('s:sheets/s:sheet',ns):
                target=rels[x.attrib[relns+'id']]
                path=posixpath.normpath('xl/'+target) if not target.startswith('/') else target.lstrip('/')
                if not re.fullmatch(r'xl/worksheets/sheet[0-9]+\.xml',path):raise ValueError('worksheet path')
                cells=[]
                for c in xml(z,path).findall('.//s:sheetData/s:row/s:c',ns):
                    kind=c.attrib.get('t','n');v=c.findtext('s:v',namespaces=ns);formula=c.findtext('s:f',namespaces=ns)
                    if kind=='inlineStr':v=''.join(t.text or '' for t in c.findall('.//s:t',ns))
                    elif kind=='s' and v is not None:v=strings[int(v)]
                    if v is None and formula is None:continue
                    addr=c.attrib['r']
                    if not re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]{0,6}',addr):raise ValueError('cell address')
                    style=int(c.attrib.get('s','0'));fmt=formats[style]
                    cells.append({'cell':addr,'type':kind,'value':v,'format_id':fmt,'custom_format':custom.get(fmt),'formula':formula})
                if not cells or len({c['cell'] for c in cells})!=len(cells):raise ValueError('empty or duplicate worksheet')
                total+=len(cells);sheets.append({'name':x.attrib['name'],'cells':cells})
            if not sheets or total<10 or total>20000:raise ValueError('workbook coverage')
            tables=[]
            for path in sorted(names):
                if re.fullmatch(r'xl/tables/table[0-9]+\.xml',path):
                    x=xml(z,path);tables.append({'name':x.attrib.get('name'),'range':x.attrib.get('ref'),'columns':[c.attrib['name'] for c in x.findall('s:tableColumns/s:tableColumn',ns)]})
            return {'sheets':sheets,'tables':tables,'nonempty_cells':total}
    def fetch():
        if meta.get('status')!='ok' or meta.get('license_id')!='on-oglo':raise ValueError('Ontario metadata not current')
        resources=[x for x in meta['resources'] if x.get('format','').upper()=='XLSX']
        if not 2<=len(resources)<=100 or not {x['file'] for x in previous.get('files',[])}.issubset({x['id'] for x in resources}):raise ValueError('Ontario workbook inventory')
        def one(x):
            url=x['url'];u=urllib.parse.urlsplit(url)
            if u.scheme!='https' or u.hostname!='data.ontario.ca' or u.username or u.password or u.query or u.fragment or not u.path.startswith('/dataset/6e252f87-6578-4929-a4f0-21b6fc0bfe4f/resource/') or not u.path.endswith('.xlsx'):raise ValueError('Ontario workbook URL')
            raw=checked(url);d=parse(raw)
            return dict(file=x['id'],period=x['name'],source=url,sha256=digest(raw),**d)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:files=list(pool.map(one,resources))
        return dict(source=meta['source'],license='OGL-Ontario',attribution='Government of Ontario, Open Government Licence – Ontario',files=files,scope='All XLSX resources in the licensed Ontario personal income tax dataset; raw cells and number formats, no executed formulas or inferred applicability',authority='official published tables; not a personal tax calculation')
    return state(previous,now,fetch)
LAW_SECTION_SCOPE={
 'eng/acts/I-3.3.xml':'income-tax',
 'eng/acts/E-15.xml':'excise-and-sales-tax',
 'eng/acts/E-5.6.xml':'employment-insurance',
 'eng/acts/C-8.xml':'canada-pension-plan',
 'eng/acts/C-44.xml':'federal-corporations',
 'eng/regulations/C.R.C.,_c._945.xml':'income-tax-regulations'
}
LIMS='{http://justice.gc.ca/lims}'
def parse_law_sections(raw,path,expected_sha,commit):
    # Git blob identity proves we read the exact version in the official inventory.
    if hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()!=expected_sha:raise ValueError('law blob identity')
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('unsafe law XML')
    root=ET.fromstring(raw)
    if root.tag not in ('Statute','Regulation') or root.attrib.get('{http://www.w3.org/XML/1998/namespace}lang')!='en':raise ValueError('law XML identity')
    rows=[];seen=set();parents={child:parent for parent in root.iter() for child in parent}
    def structural_key(x):
        pieces=[]
        while x in parents:
            p=parents[x];pieces.append(x.tag+'['+str(list(p).index(x))+']');x=p
        return '/'.join(reversed(pieces))
    for x in root.iter('Section'):
        fid=x.attrib.get(LIMS+'fid') or x.attrib.get(LIMS+'id')
        stable=bool(fid and re.fullmatch(r'[0-9]+',fid))
        key=path+'#'+(fid if stable else 'structure:'+structural_key(x))
        if key in seen:raise ValueError('duplicate section identifier')
        seen.add(key)
        # Preserve exact structural XML fingerprint and declared dates; no inference of applicability.
        h=digest(ET.tostring(x,encoding='utf-8'))
        dates={k:x.attrib.get(LIMS+k) for k in ('inforce-start-date','inforce-end-date','lastAmendedDate','enacted-date')}
        for v in dates.values():
            if v:datetime.date.fromisoformat(v)
        rows.append({'id':key,'identity_type':'official-fid' if stable else 'structural-position-review-only','path':path,'section':x.findtext('Label'),'heading':''.join(x.find('MarginalNote').itertext()) if x.find('MarginalNote') is not None else None,'dates':dates,'in_force_attribute':x.attrib.get('in-force'),'topic':LAW_SECTION_SCOPE.get(path,'unclassified'),'sha256':h,'source':'https://raw.githubusercontent.com/justicecanada/laws-lois-xml/'+commit+'/'+path})
    if not rows:raise ValueError('no law sections')
    # The complete document fingerprint also monitors non-section material, schedules and amendments.
    rows.append({'id':path+'#document','path':path,'section':None,'heading':'Whole document including material outside Section elements','dates':{k:root.attrib.get(LIMS+k) for k in ('pit-date','current-date','lastAmendedDate')},'topic':LAW_SECTION_SCOPE.get(path,'unclassified'),'sha256':digest(raw),'source':'https://raw.githubusercontent.com/justicecanada/laws-lois-xml/'+commit+'/'+path})
    return rows
def law_sections(previous,repo,checked,now):
    def fetch():
        if repo.get('status')!='ok':raise ValueError('law inventory unavailable')
        commit=repo['commit']; inventory={x['path']:x for x in repo['rows']}
        old_docs=previous.get('documents',{});old_rows={}
        if not set(old_docs).issubset(LAW_SECTION_SCOPE):raise ValueError('monitored law scope removed')
        for r in previous.get('rows',[]):old_rows.setdefault(r['path'],[]).append(r)
        def one(path):
            row=inventory[path]
            if old_docs.get(path)==row['sha'] and old_rows.get(path):return path,row['sha'],old_rows[path]
            if row['size']>24000000:raise ValueError('law document exceeds reviewed size bound')
            url='https://raw.githubusercontent.com/justicecanada/laws-lois-xml/'+commit+'/'+path
            raw=checked(url,24000000)
            if len(raw)!=row['size']:raise ValueError('law size changed')
            return path,row['sha'],parse_law_sections(raw,path,row['sha'],commit)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(one,sorted(LAW_SECTION_SCOPE)))
        rows=[r for _,_,rr in results for r in rr]
        if len({r['id'] for r in rows})!=len(rows):raise ValueError('section coverage')
        return dict(source='https://github.com/justicecanada/laws-lois-xml',commit=commit,documents={p:h for p,h,_ in results},rows=rows,sha256=digest(json.dumps({r['id']:r['sha256'] for r in rows},sort_keys=True).encode()),license='OGL-Canada',attribution='Department of Justice Canada; derived section index, not official reproduction',scope='Selected federal Acts and Income Tax Regulations, all Section elements plus complete-document hashes; no automatic legal interpretation or eligibility',authority='official XML structural evidence')
    return state(previous,now,fetch)

FON_URL='https://financesofthenation.ca/tools/fon-tax-rates-explorer.html'
def parse_fon(raw):
    import math
    html=raw.decode('utf-8')
    marker='window.FON_DATA = '
    if html.count(marker)!=1:raise ValueError('FON data identity')
    d,_=json.JSONDecoder().raw_decode(html.split(marker,1)[1])
    meta=d['meta']
    if meta['tool_name']!='Tax Rates Explorer' or meta['tool_url']!='https://financesofthenation.ca/statutory-tax-rates/' or not meta['licence_text'].startswith('Licensed under CC BY 4.0.') or 'https://creativecommons.org/licenses/by/4.0/' not in html:raise ValueError('FON source/licence')
    build=datetime.datetime.strptime(meta['build_date'],'%B %d, %Y').date()
    if build>datetime.date.today():raise ValueError('future FON build')
    stat=d['stat'];fuel=d['fuel'];years=stat['years'];months=fuel['months']
    if years!=list(range(1960,meta['latest_year']+1)) or not 2026<=years[-1]<=datetime.date.today().year+1:raise ValueError('FON annual period')
    if not months or months[0]!='1922-04' or months[-1]!=meta['latest_month'] or len(months)>3000:raise ValueError('FON monthly period')
    def month_number(x):
        if not re.fullmatch(r'\d{4}-(?:0[1-9]|1[0-2])',x):raise ValueError('FON month')
        return int(x[:4])*12+int(x[-2:])
    if any(month_number(b)!=month_number(a)+1 for a,b in zip(months,months[1:])):raise ValueError('FON month continuity')
    codes=set('AB BC MB NB NL NS NT NU ON PE QC SK YT AVG'.split())
    if len(stat['provinces'])!=len(codes) or {p['code'] for p in stat['provinces']}!=codes:raise ValueError('FON regions')
    tax_ids={str(t['taxid']):t for t in stat['taxes']}
    if {k:t['key'] for k,t in tax_ids.items()}!={'1':'cit','2':'sbt','3':'mp','4':'pit','5':'sales'} or set(stat['series'])!=set(tax_ids):raise ValueError('FON categories')
    files=[]
    def numeric(v,bound):
        if v is not None and (type(v) not in (int,float) or not math.isfinite(v) or abs(v)>bound):raise ValueError('FON numeric')
    def add(name,data):
        b=json.dumps(data,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8')
        files.append({'file':name,'sha256':digest(b),'source':FON_URL,'data':data})
    for tax,regions in sorted(stat['series'].items()):
        expected=codes if tax=='4' else codes-{'NT','NU','YT'}
        if set(regions)!=expected:raise ValueError('FON tax region coverage')
        for region,values in sorted(regions.items()):
            if set(values)!=set('fpt') or any(not isinstance(v,list) or len(v)!=len(years) for v in values.values()):raise ValueError('FON series shape')
            for v in values.values():
                for x in v:numeric(x,2)
            add('stat/'+tax+'/'+region,{'tax':tax_ids[tax],'region':region,'years':years,'rates':values,'unit':'fraction','scope':'Annual published reference; not effective-day rates or personal liability'})
    jurisdiction={j['code']:j for j in fuel['jurisdictions']}
    if len(jurisdiction)!=len(fuel['jurisdictions']) or set(jurisdiction)!=set('VAN VIC BC AB SK MB ON MTL QC NB NS PE NL'.split()) or set(fuel['series'])!=set(jurisdiction):raise ValueError('FON fuel region coverage')
    for region,columns in sorted(fuel['series'].items()):
        if not columns or len(columns)>30:raise ValueError('FON fuel columns')
        for name,runs in columns.items():
            if not isinstance(runs,list) or not runs:raise ValueError('FON RLE series')
            total=0
            for pair in runs:
                if not isinstance(pair,list) or len(pair)!=2 or type(pair[1]) is not int or pair[1]<=0:raise ValueError('FON RLE pair')
                numeric(pair[0],1000);total+=pair[1]
            if total!=len(months):raise ValueError('FON RLE period coverage')
        comp=[x for x in fuel['components'] if x['sheet']==jurisdiction[region]['sheet']]
        if not comp or any(x['column'] not in columns for x in comp):raise ValueError('FON component mapping')
        add('fuel/'+region,{'jurisdiction':jurisdiction[region],'months':months,'columns_rle':columns,'components':comp,'unit':'cents_per_litre','scope':'Monthly published fuel-tax components; null means no published observation'})
    if {x['sheet'] for x in fuel['components']}-{j['sheet'] for j in jurisdiction.values()}:raise ValueError('FON orphan component')
    return dict(source=FON_URL,sha256=digest(raw),files=files,license='CC-BY-4.0',attribution='Finances of the Nation Tax Rates Explorer, https://financesofthenation.ca/statutory-tax-rates/ ; CC BY 4.0',license_url='https://creativecommons.org/licenses/by/4.0/',build_date=build.isoformat(),latest_year=years[-1],latest_month=months[-1],stat_years=len(years),fuel_months=len(months),scope='All published annual rate series and monthly fuel component series; normalized JSON, not QET or complete tax calculations',authority='supplementary research dataset')
def fon_rates(previous,checked,now):
    def fetch():
        result=parse_fon(checked(FON_URL))
        if not {x['file'] for x in previous.get('files',[])}.issubset({x['file'] for x in result['files']}) or result['latest_year']<previous.get('latest_year',0) or result['latest_month']<previous.get('latest_month',''):raise ValueError('FON coverage loss')
        return result
    return state(previous,now,fetch)


TAXTIPS_RSS_URL='https://www.taxtips.ca/feed.xml'
def taxtips_notices(previous,checked,now):
    """Publisher-provided notification feed; retain links/dates only, not protected table/article content."""
    def fetch():
        from email.utils import parsedate_to_datetime
        raw=checked(TAXTIPS_RSS_URL,250000)
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('unsafe RSS')
        root=ET.fromstring(raw)
        if root.tag!='rss' or root.find('channel') is None:raise ValueError('RSS schema')
        items=root.findall('channel/item')
        if not 1<=len(items)<=500:raise ValueError('RSS count')
        records={}
        for x in items:
            link=x.findtext('link');pub=x.findtext('pubDate')
            u=urllib.parse.urlsplit(link or '')
            if u.scheme!='https' or u.hostname not in ('taxtips.ca','www.taxtips.ca','mailchi.mp','www.linkedin.com','www.canada.ca') or u.query or u.username or u.password or u.port not in (None,443) or len(link)>2000:raise ValueError('RSS link identity')
            stamp=parsedate_to_datetime(pub)
            if stamp.tzinfo is None or stamp>datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(days=1):raise ValueError('RSS timestamp')
            item={'link':link,'published':stamp.astimezone(datetime.timezone.utc).isoformat()}
            key=link+'|'+item['published']
            records[key]={'file':digest(key.encode()),'sha256':digest(json.dumps(item,sort_keys=True).encode()),'source':TAXTIPS_RSS_URL,'data':item}
        # RSS is rolling, not a complete archive. Keep seen notices to avoid classifying expiry as a legal removal.
        merged={x['file']:x for x in previous.get('files',[])}
        merged.update({x['file']:x for x in records.values()})
        if len(merged)>5000:raise ValueError('RSS archive capacity')
        return dict(source=TAXTIPS_RSS_URL,sha256=digest(raw),files=sorted(merged.values(),key=lambda x:x['file']),current_feed_count=len(items),license='link-and-publication-date-metadata-only; no article or table copied',attribution='TaxTips.ca, https://www.taxtips.ca/',scope='Editorial update notices only; not numeric tax evidence, not legal changes',authority='publisher RSS notifications')
    return state(previous,now,fetch)


# Current consolidated statute references; no trust qualification or tax liability inferred.
QET_ON_URL='https://www.ontario.ca/laws/api/v2/legislation/en/doc-search/statute/07t11'
QET_BC_URL='https://free.bcpublications.ca/civix/document/id/complete/statreg/96215_01'
def qet_statute_text(html):
    from html import unescape
    return ' '.join(unescape(re.sub(r'<[^>]*>',' ',html)).split())
def qet_one(pattern,text):
    m=re.findall(pattern,text)
    if len(m)!=1:raise ValueError('QET statutory identity/ambiguity')
    return m[0]
def qet_rate(s):
    import decimal
    r=decimal.Decimal(s)/100
    if not decimal.Decimal('0')<r<decimal.Decimal('1'):raise ValueError('QET rate')
    return str(r)
def parse_qet_on(raw):
    d=json.loads(raw)
    if d['state']!='current' or d['title']!='Taxation Act, 2007, S.O. 2007, c. 11, Sched. A' or d['docSource']!='elaws/07t11_e.html':raise ValueError('Ontario statute identity')
    asof=datetime.datetime.fromisoformat(d['dateFrom']).date()
    if asof>datetime.date.today():raise ValueError('Ontario future consolidation')
    t=qet_statute_text(d['content'])
    qet_one(r'Despite subsection \(1\), the amount of tax payable under this Division for a taxation year by an individual that is a qualifying environmental trust at the end of the year is the amount determined by multiplying the amount of the trust’s income for the year for the purposes of Part XII\.4 of the Federal Act by the percentage that would be the basic rate of tax for a corporation that has the same taxation year\.',t)
    # Require all historical periods and the final open-ended band. A new band invalidates this parser.
    rate=qet_one(r'A corporation’s basic rate of tax for a taxation year is the sum of, \(a\) 14 per cent multiplied by the ratio of the number of days in the taxation year that are before July 1, 2010 to the total number of days in the taxation year; \(b\) 12 per cent multiplied by the ratio of the number of days in the taxation year that are after June 30, 2010 and before July 1, 2011 to the total number of days in the taxation year; \(c\) (\d+(?:\.\d+)?) per cent multiplied by the ratio of the number of days in the taxation year that are after June 30, 2011 to the total number of days in the taxation year\. \(d\), \(e\) Repealed',t)
    return {'region':'ON','rate':qet_rate(rate),'rate_basis':'Part XII.4 income times corporate basic rate, for a tax year wholly within the final rate period','effective_from':'2011-07-01','consolidation_date':asof.isoformat(),'statute':'Taxation Act, 2007','sections':['5(2)','29(2)(c)'],'source':QET_ON_URL,'source_sha256':digest(raw),'license':'Ontario legal materials, unofficial derived reference','license_url':'https://www.ontario.ca/page/copyright-information','production_eligible':False}
def parse_qet_bc(raw):
    t=qet_statute_text(raw.decode('utf-8'))
    date=qet_one(r'This Act is current to ([A-Z][a-z]+ \d{1,2}, \d{4})',t)
    asof=datetime.datetime.strptime(date,'%B %d, %Y').date()
    if not 0<=(datetime.date.today()-asof).days<=90 or 'Income Tax Act [RSBC 1996] CHAPTER 215' not in t:raise ValueError('BC current consolidation')
    rate=qet_one(r'Qualifying environmental trusts: tax and tax credit 25 \(1\) In this section, "qualifying environmental trust" means a qualifying environmental trust, as defined in section 248 \(1\) of the federal Act, except that a reference in that definition to "province" is to be read as a reference to British Columbia\. \(2\) For each taxation year, a qualifying environmental trust must pay tax equal to (\d+(?:\.\d+)?)% of its income that is subject to tax under Part XII\.4 of the federal Act for that taxation year, and for these purposes Part XII\.4 of the federal Act applies\.',t)
    return {'region':'BC','rate':qet_rate(rate),'rate_basis':'Part XII.4 income; BC trust as defined in s25(1)','effective_from':None,'consolidation_date':asof.isoformat(),'statute':'Income Tax Act [RSBC 1996] c215','sections':['25(1)','25(2)'],'source':QET_BC_URL,'source_sha256':digest(raw),'license':'BC King’s Printer; derived statutory facts only','license_url':'https://www.bclaws.gov.bc.ca/faq.html','production_eligible':False}
def qet_statute(previous,checked,now,region):
    url,parse={'ON':(QET_ON_URL,parse_qet_on),'BC':(QET_BC_URL,parse_qet_bc),'SK':(QET_SK_URL,parse_qet_sk)}[region]
    def fetch():
        raw=sk_checked(url,4000000) if region=='SK' else checked(url,4000000);r=parse(raw)
        # Stable rate/rule record; changing publication metadata does not replace evidence silently.
        return dict(source=url,sha256=digest(raw),rows=[r],scope='Consolidated statutory QET rate reference, not an eligibility decision or personal liability',license=r['license'],authority='provincial statutory publication')
    return state(previous,now,fetch)


QET_SK_URL='https://publications.saskatchewan.ca/api/v1/products/583/formats/806/download'
# Public DigiCert intermediate, not a new root. Official CA download:
# https://cacerts.digicert.com/DigiCertGlobalG2TLSRSASHA2562020CA1-1.crt.pem
# Fingerprint independently published on DigiCert's CA certificate list.
SK_INTERMEDIATE_SHA256='c8025f9fc65fdfc95b3ca8cc7867b9a587b5277973957917463fc813d0b625a9'
SK_INTERMEDIATE_PEM="""-----BEGIN CERTIFICATE-----
MIIEyDCCA7CgAwIBAgIQDPW9BitWAvR6uFAsI8zwZjANBgkqhkiG9w0BAQsFADBh
MQswCQYDVQQGEwJVUzEVMBMGA1UEChMMRGlnaUNlcnQgSW5jMRkwFwYDVQQLExB3
d3cuZGlnaWNlcnQuY29tMSAwHgYDVQQDExdEaWdpQ2VydCBHbG9iYWwgUm9vdCBH
MjAeFw0yMTAzMzAwMDAwMDBaFw0zMTAzMjkyMzU5NTlaMFkxCzAJBgNVBAYTAlVT
MRUwEwYDVQQKEwxEaWdpQ2VydCBJbmMxMzAxBgNVBAMTKkRpZ2lDZXJ0IEdsb2Jh
bCBHMiBUTFMgUlNBIFNIQTI1NiAyMDIwIENBMTCCASIwDQYJKoZIhvcNAQEBBQAD
ggEPADCCAQoCggEBAMz3EGJPprtjb+2QUlbFbSd7ehJWivH0+dbn4Y+9lavyYEEV
cNsSAPonCrVXOFt9slGTcZUOakGUWzUb+nv6u8W+JDD+Vu/E832X4xT1FE3LpxDy
FuqrIvAxIhFhaZAmunjZlx/jfWardUSVc8is/+9dCopZQ+GssjoP80j812s3wWPc
3kbW20X+fSP9kOhRBx5Ro1/tSUZUfyyIxfQTnJcVPAPooTncaQwywa8WV0yUR0J8
osicfebUTVSvQpmowQTCd5zWSOTOEeAqgJnwQ3DPP3Zr0UxJqyRewg2C/Uaoq2yT
zGJSQnWS+Jr6Xl6ysGHlHx+5fwmY6D36g39HaaECAwEAAaOCAYIwggF+MBIGA1Ud
EwEB/wQIMAYBAf8CAQAwHQYDVR0OBBYEFHSFgMBmx9833s+9KTeqAx2+7c0XMB8G
A1UdIwQYMBaAFE4iVCAYlebjbuYP+vq5Eu0GF485MA4GA1UdDwEB/wQEAwIBhjAd
BgNVHSUEFjAUBggrBgEFBQcDAQYIKwYBBQUHAwIwdgYIKwYBBQUHAQEEajBoMCQG
CCsGAQUFBzABhhhodHRwOi8vb2NzcC5kaWdpY2VydC5jb20wQAYIKwYBBQUHMAKG
NGh0dHA6Ly9jYWNlcnRzLmRpZ2ljZXJ0LmNvbS9EaWdpQ2VydEdsb2JhbFJvb3RH
Mi5jcnQwQgYDVR0fBDswOTA3oDWgM4YxaHR0cDovL2NybDMuZGlnaWNlcnQuY29t
L0RpZ2lDZXJ0R2xvYmFsUm9vdEcyLmNybDA9BgNVHSAENjA0MAsGCWCGSAGG/WwC
ATAHBgVngQwBATAIBgZngQwBAgEwCAYGZ4EMAQICMAgGBmeBDAECAzANBgkqhkiG
9w0BAQsFAAOCAQEAkPFwyyiXaZd8dP3A+iZ7U6utzWX9upwGnIrXWkOH7U1MVl+t
wcW1BSAuWdH/SvWgKtiwla3JLko716f2b4gp/DA/JIS7w7d7kwcsr4drdjPtAFVS
slme5LnQ89/nD/7d+MS5EHKBCQRfz5eeLjJ1js+aWNJXMX43AYGyZm0pGrFmCW3R
bpD0ufovARTFXFZkAdl9h6g4U5+LXUZtXMYnhIHUfoyMo5tS58aI7Dd8KvvwVVo4
chDYABPPTHPbqjc1qCmBaZx2vN4Ye5DUys/vZwP9BFohFrH/6j/f3IL16/RZkiMN
JCqVJUzKoZHm1Lesh3Sz8W2jmdv51b2EQJ8HmA==
-----END CERTIFICATE-----"""
def sk_chain_context(cafile=None):
    import ssl
    der=ssl.PEM_cert_to_DER_cert(SK_INTERMEDIATE_PEM)
    if digest(der)!=SK_INTERMEDIATE_SHA256:raise ValueError('SK intermediate fingerprint')
    ctx=ssl.create_default_context(cafile=cafile)
    # An intermediate may complete a chain but cannot terminate it.
    ctx.verify_flags &= ~getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0)
    ctx.load_verify_locations(cadata=SK_INTERMEDIATE_PEM)
    if not ctx.check_hostname or ctx.verify_mode!=ssl.CERT_REQUIRED:raise ValueError('SK TLS policy')
    return ctx
def sk_chain_get(u,n,ctx):
    import urllib.error
    if u not in (QET_SK_URL,'https://publications.saskatchewan.ca/robots.txt'):raise ValueError('SK endpoint')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**kw):raise ValueError('SK redirect denied')
    op=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ctx))
    try:
        with op.open(urllib.request.Request(u,headers={'User-Agent':'CanadaOpenRegistryFeed/1.0'}),timeout=20) as r:
            b=r.read(n+1);c=r.status
    except urllib.error.HTTPError as e:
        if e.code==404 and u.endswith('/robots.txt'):return b'',404
        raise ValueError('SK HTTP '+str(e.code)) from e
    if len(b)>n:raise ValueError('SK response size')
    return b,c
def sk_checked(url,limit):
    # Native trust first; on incomplete-chain error use scoped strict context.
    import subprocess,shutil,urllib.robotparser
    if url!=QET_SK_URL:raise ValueError('SK endpoint')
    exe=shutil.which('curl.exe') or shutil.which('curl')
    if not exe:raise ValueError('native TLS client unavailable')
    ctx=None
    def get(u,n):
        nonlocal ctx
        if ctx is not None:return sk_chain_get(u,n,ctx)
        p=subprocess.run([exe,'--silent','--show-error','--max-time','20','--max-filesize',str(n),'--proto','=https','--user-agent','CanadaOpenRegistryFeed/1.0','--write-out','\n%{http_code}',u],capture_output=True,timeout=24,check=False)
        if p.returncode==60:
            ctx=sk_chain_context()
            return sk_chain_get(u,n,ctx)
        if p.returncode:raise ValueError('SK native curl exit '+str(p.returncode))
        b,code=p.stdout.rsplit(b'\n',1)
        if len(b)>n:raise ValueError('SK response size')
        return b,int(code)
    b,c=get('https://publications.saskatchewan.ca/robots.txt',250000)
    rp=urllib.robotparser.RobotFileParser()
    if c==404:rp.parse(['User-agent: *','Allow: /'])
    elif c==200:rp.parse(b.decode('utf-8').splitlines())
    else:raise ValueError('SK robots HTTP '+str(c))
    if not rp.can_fetch('CanadaOpenRegistryFeed/1.0',url):raise ValueError('SK robots denied')
    b,c=get(url,limit)
    if c!=200:raise ValueError('SK HTTP '+str(c))
    return b
def pdf_text(raw):
    import shutil,subprocess,unicodedata
    if not raw.startswith(b'%PDF-') or len(raw)>4000000:raise ValueError('PDF identity/size')
    try:
        from pypdf import PdfReader
        f=PdfReader(io.BytesIO(raw))
        if not 1<=len(f.pages)<=500:raise ValueError('PDF page count')
        pages=[p.extract_text() or '' for p in f.pages]
    except Exception as e:
        if not isinstance(e,ImportError) and type(e).__name__!='DependencyError':raise
        exe=shutil.which('pdftotext')
        if not exe:raise ValueError('PDF text engine unavailable') from e
        p=subprocess.run([exe,'-enc','UTF-8','-','-'],input=raw,capture_output=True,timeout=45,check=True)
        if len(p.stdout)>10000000:raise ValueError('PDF text size')
        pages=p.stdout.decode('utf-8').split('\f')
    if not 1<=len(pages)<=501:raise ValueError('PDF page count')
    return [' '.join(unicodedata.normalize('NFKC',p).split()) for p in pages]

def parse_qet_sk(raw):
    pages=pdf_text(raw)
    cover=pages[0]
    if not re.search(r'Chapter I[-‑‐]2\.01',cover) or 'Statutes of Saskatchewan, 2000' not in cover or 'This consolidation is not official' not in cover:raise ValueError('SK act identity')
    p=[s for s in pages if 'Rates of tax' in s and 'For the purposes of sections 56.1 to 56.3 and 64.2, the rate of tax GR is:' in s]
    if len(p)!=1:raise ValueError('SK s56 identity')
    rate=qet_one(r'56\s*\(1\) For the purposes of sections 56\.1 to 56\.3 and 64\.2, the rate of tax GR is: \(a\) 11\.5% for the period commencing on July 1, 2017 and ending on December 31, 2017; and \(b\) (\d+(?:\.\d+)?)% for the period commencing January 1, 2018\. \(2\)',p[0])
    q=[s for s in pages if 'Mining reclamation trust tax credit' in s and 'For each taxation year, a qualifying environmental trust must pay a tax' in s]
    if len(q)!=1:raise ValueError('SK s67 identity')
    qet_one(r'67\s*\(1\) This section applies to qualifying environmental trusts that relate to mines situated in Saskatchewan\. \(2\) For each taxation year, a qualifying environmental trust must pay a tax equal to the total of all amounts T calculated in accordance with the following formula with respect to each period in the taxation year to which a different rate of tax set out in subsection 56\(1\) applies:',q[0])
    if 'GR is the rate of tax set out in subsection 56(1) that applies to the period in the taxation year;' not in q[0] or 'Part XII.4 of the federal Act' not in q[0] or 'DP is the number of days in the period in the taxation year;' not in q[0] or 'DY is the number of days in the taxation year.' not in q[0]:raise ValueError('SK formula scope')
    return {'region':'SK','rate':qet_rate(rate),'rate_basis':'Section 67 mine-related QET only; Part XII.4 income times general corporate rate weighted by days, for a tax year wholly within final rate period','effective_from':'2018-01-01','consolidation_date':None,'statute':'The Income Tax Act, 2000, SS 2000 c I-2.01','sections':['56(1)(b)','67(1)','67(2)'],'source':QET_SK_URL,'source_sha256':digest(raw),'license':'Saskatchewan King’s Printer; numerical facts and section references only, unofficial consolidation','license_url':'https://www.saskatchewan.ca/Copyright','production_eligible':False}
BRACKET_CSV='https://canadataxplanner.com/canada-tax-brackets-'
def bracket_fingerprint(bands):
    import decimal
    def canon(x):
        n=decimal.Decimal(str(x))
        if not n.is_finite():raise ValueError('nonfinite bracket')
        return format(n.normalize(),'f') if n else '0'
    return digest(json.dumps([[canon(a),None if b is None else canon(b),canon(c)] for a,b,c in bands],separators=(',',':')).encode())
def bracket_crosscheck(previous,checked,now):
    def fetch():
        import decimal,collections
        y=datetime.date.today().year
        url=BRACKET_CSV+str(y+1)+'.csv'
        raw=checked(url,100000)
        rd=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
        if rd.fieldnames!=['year','jurisdiction_code','jurisdiction','bracket','from_cad','to_cad','rate_percent','basic_personal_amount_cad','status']:raise ValueError('bracket CSV schema')
        groups=collections.defaultdict(list)
        for r in rd:
            if None in r or any(v is None for v in r.values()) or int(r['year']) not in (y,y+1) or r['jurisdiction_code'] not in REGIONS|{'FED'} or r['status'] not in ('final','provisional','pending'):raise ValueError('bracket CSV scope')
            groups[(int(r['year']),r['jurisdiction_code'])].append(r)
        if set(groups)!={(yr,reg) for yr in (y,y+1) for reg in REGIONS|{'FED'}}:raise ValueError('bracket CSV coverage')
        rows=[]
        for (yr,reg),g in sorted(groups.items()):
            g.sort(key=lambda r:int(r['bracket']))
            prior=decimal.Decimal(0);bands=[]
            for i,r in enumerate(g):
                lo=decimal.Decimal(r['from_cad']);hi=decimal.Decimal(r['to_cad']) if r['to_cad'] else None;rate=decimal.Decimal(r['rate_percent'])/100
                if int(r['bracket'])!=i+1 or lo!=prior or not lo.is_finite() or not rate.is_finite() or not 0<rate<1 or (hi is not None and (not hi.is_finite() or hi<=lo)) or (hi is None)!=(i==len(g)-1):raise ValueError('bracket CSV continuity')
                bands.append((lo,hi,rate));prior=hi
            rows.append({'year':yr,'region':reg,'bands':len(bands),'fingerprint':bracket_fingerprint(bands),'threshold_fingerprint':digest(json.dumps([int(b) for a,b,c in bands if b is not None],separators=(',',':')).encode()),'publisher_status':'final' if all(r['status']=='final' for r in g) else 'provisional'})
        return dict(source=url,sha256=digest(raw),rows=rows,scope='Numerical fingerprint cross-check only, no third-party table republished; publisher uses CRA T4127, not independent legal authority',license='Derived non-reversible fingerprints and counts only',authority='secondary publisher')
    return state(previous,now,fetch)

QC_FINANCE_PUBLICATIONS='https://www.quebec.ca/gouvernement/ministeres-organismes/finances/publications'
def parse_qc_finance_thresholds(raw,year,url):
    pages=pdf_text(raw)
    target=[p for p in pages if 'TABLEAU 3' in p and 'Table d’imposition' in p and 'Seuil maximal de la première tranche de revenu imposable' in p]
    if len(target)!=1:raise ValueError('QC finance table identity')
    t=target[0]
    if not re.search(r'\b'+str(year-1)+r'\s+'+str(year)+r'\s+Table d’imposition',t):raise ValueError('QC finance year')
    money=r'(\d{1,3} \d{3})'
    values=[]
    for label in ('première','deuxième','troisième'):
        x=qet_one('Seuil maximal de la '+label+r' tranche de revenu imposable '+money+' '+money+r'(?=\s*[–—-])',t)
        values.append([int(v.replace(' ','')) for v in x])
    bpa=qet_one(r'Montant personnel de base '+money+' '+money+r'\s+Montant des besoins essentiels reconnus',t)
    hsf=[p for p in pages if 'TABLEAU 3' in p and 'Cotisation de 1 % des particuliers au Fonds des services de santé' in p]
    if len(hsf)!=1:raise ValueError('QC individual HSF table identity')
    ht=hsf[0]
    if not re.search(r'\b'+str(year-1)+r'\s+'+str(year)+r'\s+Seuils de réduction',ht):raise ValueError('QC individual HSF year')
    hs=qet_one(r'Cotisation de (1) % des particuliers au Fonds des services de santé\s+[–—-]\s+Seuil maximal de la première tranche de revenu '+money+' '+money+r'\s+[–—-]\s+Seuil maximal de la deuxième tranche de revenu '+money+' '+money,ht)
    first=[int(v.replace(' ','')) for v in hs[1:3]]
    second=[int(v.replace(' ','')) for v in hs[3:5]]
    if any(not 0<a<b<1000000 for a,b in zip(first,second)):raise ValueError('QC individual HSF thresholds')
    out=[]
    for i,y in enumerate((year-1,year)):
        bounds=[v[i] for v in values]
        if not 0<bounds[0]<bounds[1]<bounds[2]:raise ValueError('QC thresholds continuity')
        out.append({'year':y,'region':'QC','thresholds_CAD':bounds,'basic_personal_amount_CAD':int(bpa[i].replace(' ','')),'individual_hsf':{'first_threshold_CAD':first[i],'second_threshold_CAD':second[i],'rate':'0.01','scope':'Published indexed thresholds only; contribution caps and eligibility require independent evidence'},'source':url,'source_sha256':digest(raw),'scope':'Published indexed thresholds only; no marginal rate determination','production_eligible':False})
    return out
def qc_finance_thresholds(previous,checked,now):
    def fetch():
        from html import unescape
        y=datetime.date.today().year
        page=checked(QC_FINANCE_PUBLICATIONS,4000000).decode('utf-8')
        found={}
        for a in re.findall(r'<a\b[^>]*>.*?</a>',page,re.S|re.I):
            name=qet_statute_text(a)
            m=re.search(r"Paramètres du régime d['’]imposition des particuliers\s*[-–]\s*(20\d{2})",name)
            if not m:continue
            yr=int(m[1])
            if yr not in (y,y+1):continue
            url=unescape(qet_one(r'href="([^"]+)"',a))
            if url!='https://cdn-contenu.quebec.ca/cdn-contenu/adm/min/finances/publications-adm/parametres/AUTFR_RegimeImpot'+str(yr)+'.pdf':raise ValueError('QC PDF URL identity')
            if yr in found and found[yr]!=url:raise ValueError('QC PDF duplicate')
            found[yr]=url
        if not found:raise ValueError('QC finance publication missing')
        yr=max(found)
        if previous.get('latest_year',0)>yr:raise ValueError('QC publication regression')
        raw=checked(found[yr],2000000);rows=parse_qc_finance_thresholds(raw,yr,found[yr])
        return dict(source=found[yr],sha256=digest(raw),rows=rows,latest_year=yr,scope='Official indexed thresholds and basic personal amount, no rates inferred',authority='Quebec Ministry of Finance',license='Derived numerical facts only; no publication reproduced')
    return state(previous,now,fetch)

QC_FUEL_BULLETIN='https://cdn-contenu.quebec.ca/cdn-contenu/adm/min/finances/publications-adm/Bulletins/EN/BULEN_2026-9.pdf'
def qc_fuel_reference_pages(pages,source_sha):
    import decimal
    target=[x for x in pages if '2026-9' in x and 'Temporary fuel tax reduction' in x and 'regular rates of the specific tax on fuel' in x]
    if len(target)!=1:raise ValueError('QC fuel bulletin section identity')
    t=target[0]
    if 'December 10, 2026 2026-9' not in t:raise ValueError('QC bulletin publication identity')
    date=r'([A-Z][a-z]+ \d{1,2}, \d{4})'
    amount=r'(\d+(?:\.\d+)?)'
    parse_date=lambda x:datetime.datetime.strptime(x,'%B %d, %Y').date()
    a,b=qet_one(r'temporary reduction in the fuel tax will apply from '+date+r' to '+date+r', inclusive',t)
    effective,discount,g,d=qet_one(r'effective '+date+r', the regular rates of the specific tax on fuel will be reduced by '+amount+r' cents, bringing them to '+amount+r' cents per litre of gasoline and '+amount+r' cents per litre of fuel oil',t)
    end=qet_one(r'This reduction will end on '+date+r'\.',t)
    prior,bg,bd=qet_one(r'prior to '+date+r', that is, '+amount+r' cents per litre of gasoline and '+amount+r' cents per litre of fuel oil',t)
    start,finish,restore=map(parse_date,(a,b,end))
    if parse_date(effective)!=start or parse_date(prior)!=start or restore!=finish+datetime.timedelta(days=1) or start<=datetime.date(2026,12,10):raise ValueError('QC fuel date continuity')
    if 'includes diesel fuel' not in t:raise ValueError('QC fuel oil scope')
    refund=qet_one(r'return it for receipt before '+date+r'\.',t)
    repay=qet_one(r'and remit, by '+date+r', the amount corresponding',t)
    D=decimal.Decimal
    if D(bg)-D(g)!=D(discount) or D(bd)-D(d)!=D(discount) or not all(D(0)<D(x)<D(100) for x in (discount,g,d,bg,bd)):raise ValueError('QC fuel rate continuity')
    cad=lambda x:str(D(x)/100)
    return [{'region':'QC','fuel':name,'unit':'CAD/litre','before_rate':cad(before),'temporary_rate':cad(temp),'announced_restoration_rate':cad(before),'announced_reduction':cad(discount),'publication_date':'2026-12-10','effective_from':start.isoformat(),'effective_to_inclusive':finish.isoformat(),'announced_restoration_from':restore.isoformat(),'seller_inventory_refund_form_received_before':parse_date(refund).isoformat(),'seller_inventory_remittance_due':parse_date(repay).isoformat(),'source':QC_FUEL_BULLETIN,'source_sha256':source_sha,'bulletin':'2026-9','section':'1.1.1','authority_status':'announced_measure','scope':'Regular provincial specific fuel tax only; not special regional rates, exemptions or final liability','production_eligible':False} for name,before,temp in [('gasoline',bg,g),('fuel_oil_including_diesel',bd,d)]]
def qc_fuel_reference(previous,checked,now):
    def fetch():
        raw=checked(QC_FUEL_BULLETIN,2000000)
        h=digest(raw)
        return dict(source=QC_FUEL_BULLETIN,sha256=h,rows=qc_fuel_reference_pages(pdf_text(raw),h),authority='Quebec Ministry of Finance information bulletin; announced measure',scope='2026-9 section 1.1.1; dated reference only, no automatic tax liability or later amendment inference',license='Derived numerical facts only; no publication reproduced')
    return state(previous,now,fetch)

GAZETTE_FEEDS={'gazette_part_one':('p1-eng.xml','I'),'gazette_part_two':('p2-eng.xml','II'),'gazette_part_three':('en-ls-eng.xml','III')}
def gazette_notices(previous,checked,now,key):
    """Official publication notices, not proof of commencement or tax applicability."""
    from email.utils import parsedate_to_datetime
    suffix,part=GAZETTE_FEEDS[key]
    url='https://gazette.gc.ca/rss/'+suffix
    def fetch():
        raw=checked(url,1000000)
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('unsafe Gazette RSS')
        root=ET.fromstring(raw)
        channel=root.find('channel')
        if root.tag!='rss' or channel is None:raise ValueError('Gazette RSS schema')
        title=channel.findtext('title') or ''
        if not re.fullmatch(r'Canada Gazette\s*[-–—]\s*Part '+part,title.strip()):raise ValueError('Gazette feed identity')
        items=channel.findall('item')
        if not 1<=len(items)<=1000:raise ValueError('Gazette RSS count')
        records={}
        clock=datetime.datetime.now(datetime.timezone.utc)
        scheduled=0
        invalid_dates=set()
        for x in items:
            link=x.findtext('link') or ''
            u=urllib.parse.urlsplit(link)
            if u.scheme!='https' or u.hostname!='gazette.gc.ca' or not u.path.startswith('/rp-pr/') or u.query or u.fragment or u.username or u.password or u.port not in (None,443) or len(link)>2000:raise ValueError('Gazette link identity')
            pub=x.findtext('pubDate') or ''
            if len(pub)>128:raise ValueError('Gazette date length')
            try:
                stamp=parsedate_to_datetime(pub)
                if stamp.tzinfo is None or stamp>clock+datetime.timedelta(days=30):raise ValueError('Gazette timestamp')
                stamp=stamp.astimezone(datetime.timezone.utc)
            except (ValueError,TypeError,OverflowError):stamp=None
            item={'link':link,'publisher_date':stamp.isoformat() if stamp else None,'gazette_part':part,'effective_date':None,'date_status':'valid' if stamp else 'unverified'}
            ident=digest((link+'|'+(item['publisher_date'] or pub)).encode())
            if stamp is None:
                item['publisher_date_raw']=pub
                invalid_dates.add(ident)
            elif stamp>clock and ident not in records:scheduled+=1
            records[ident]={'file':ident,'sha256':digest(json.dumps(item,sort_keys=True).encode()),'source':url,'data':item}
        merged={x['file']:x for x in previous.get('files',[])}
        merged.update(records)
        if len(merged)>10000:raise ValueError('Gazette archive capacity')
        return dict(source=url,sha256=digest(raw),files=sorted(merged.values(),key=lambda x:x['file']),current_feed_count=len(items),unique_feed_count=len(records),future_dated_count=scheduled,unverified_date_count=len(invalid_dates),license='Link and date metadata only; no document reproduced',authority='Official Canada Gazette publication notices',scope='Part '+part+'; publisher date is not effective date; no tax rate or legal interpretation')
    return state(previous,now,fetch)

# Supplemental provincial guide evidence; no legal form or tax eligibility is inferred.
MB_GUIDE_URL='https://www.gov.mb.ca/jec/busdev/business/business_structures.html'
MB_GUIDE_HEADINGS=(('h2','Sole proprietorship','sole-proprietorship'),('h2','Partnership','partnership'),('h2','Corporation','corporation'),('h3','Provincial corporation (Manitoba)','provincial-corporation'),('h3','Federal corporation','federal-corporation'),('h3','Extra-provincial registration','extra-provincial-registration'))
def parse_mb_business_guide(raw):
    if len(raw)>1000000:raise ValueError('MB guide size')
    html=raw.decode('utf-8-sig')
    headings=[(tag.lower(),qet_statute_text(body)) for tag,body in re.findall(r'<(h[1-3])\b[^>]*>(.*?)</\1>',html,re.I|re.S)]
    if headings.count(('h1','Choose Your Business Structure'))!=1 or headings.count(('h2','Disclaimer'))!=1:
        raise ValueError('MB guide identity')
    positions=[]
    for tag,label,key in MB_GUIDE_HEADINGS:
        if headings.count((tag,label))!=1:raise ValueError('MB guide required heading missing or ambiguous: '+key)
        positions.append(headings.index((tag,label)))
    if positions!=sorted(positions) or positions[-1]>=headings.index(('h2','Disclaimer')):
        raise ValueError('MB guide structure')
    h=digest(raw)
    return dict(source=MB_GUIDE_URL,sha256=h,rows=[{'region':'MB','guide_topic':key,'label':label,'source':MB_GUIDE_URL,'source_sha256':h,'production_eligible':False} for _,label,key in MB_GUIDE_HEADINGS],scope='Six headings in supplemental government business-structure guide, not an exhaustive registry or legal interpretation; extra-provincial registration is not a separate taxable legal form',license='Derived factual topic labels and SHA-256 only; no page body reproduced',authority='Manitoba government general business guidance')
def mb_business_guide(previous,checked,now):
    return state(previous,now,lambda:parse_mb_business_guide(checked(MB_GUIDE_URL,1000000)))

def mb_business_guide_self_test():
    html='<h1>Choose Your Business Structure</h1>'+''.join('<'+tag+'>'+label+'</'+tag+'>' for tag,label,_ in MB_GUIDE_HEADINGS)+'<h2>Disclaimer</h2>'
    raw=html.encode('utf-8')
    good=parse_mb_business_guide(raw)
    assert len(good['rows'])==6 and len({r['guide_topic'] for r in good['rows']})==6
    assert all(r['production_eligible'] is False for r in good['rows'])
    for bad in (raw.replace(b'Partnership',b'Other'),raw.replace(b'<h2>Partnership</h2>',b'<h2>Partnership</h2><h2>Partnership</h2>'),raw.replace(b'Choose Your Business Structure',b'Other page')):
        try:parse_mb_business_guide(bad)
        except ValueError:pass
        else:raise AssertionError('invalid MB guide accepted')
    def blocked(*args):raise ValueError('robots denied')
    previous=dict(good,status='ok',checked='previous',production_eligible=False)
    failure=mb_business_guide(previous,blocked,lambda:'attempt')
    assert failure['status']=='error' and failure['rows']==good['rows'] and failure['checked']=='previous' and failure['production_eligible'] is False
    print('PASS MB guide identity, coverage, failure retention and no eligibility promotion')

# NWT payroll tax is a separate employee levy; not an income-tax credit or deduction.
NT_PAYROLL_URL='https://www.fin.gov.nt.ca/en/services/licences-taxes-et-droits/payroll-tax-employees'
NT_PAYROLL_SCOPE='employee normally working in NWT for same employer; all taxable remuneration; separate levy not deductible from personal income tax'
def parse_nt_payroll(raw):
    from decimal import Decimal
    if len(raw)>1000000:raise ValueError('NT payroll size')
    t=qet_statute_text(raw.decode('utf-8-sig'))
    clauses=('What is NWT payroll tax?', 'it is the employee who pays the tax', 'salaries and wages, bonuses, gratuities;', 'more than 50% of your time in a year for the same employer', 'you are subject to payroll tax on all your employment earnings for the year.', 'the payroll tax cannot be deducted from personal income tax.')
    if any(t.count(z)!=1 for z in clauses):raise ValueError('NT payroll identity/scope')
    rates=re.findall(r'NWT payroll tax is a ([0-9]+(?:\.[0-9]+)?) per cent tax on income that you earn as an employee working in the NWT\.',t)
    if len(rates)!=1:raise ValueError('NT payroll rate identity')
    rate=Decimal(rates[0])/100
    if not 0<rate<Decimal('0.1'):raise ValueError('NT payroll rate range')
    h=digest(raw)
    return dict(source=NT_PAYROLL_URL,sha256=h,rows=[{'region':'NT','kind':'territorial-employee-payroll-tax','rate':str(rate),'source':NT_PAYROLL_URL,'source_sha256':h,'scope':NT_PAYROLL_SCOPE,'production_eligible':False}],scope=NT_PAYROLL_SCOPE,license='Derived numerical fact and provenance only; no page body reproduced',authority='Government of Northwest Territories Finance employee payroll guidance')
def nt_payroll(previous,checked,now):
    return state(previous,now,lambda:parse_nt_payroll(checked(NT_PAYROLL_URL,1000000)))

def nt_payroll_self_test():
    raw=('What is NWT payroll tax? NWT payroll tax is a 2 per cent tax on income that you earn as an employee working in the NWT. Although it is the employee who pays the tax, salaries and wages, bonuses, gratuities; If you normally work in the NWT (more than 50% of your time in a year for the same employer), you are subject to payroll tax on all your employment earnings for the year. the payroll tax cannot be deducted from personal income tax.').encode()
    good=parse_nt_payroll(raw)
    assert good['rows'][0]['rate']=='0.02' and good['rows'][0]['production_eligible'] is False
    for bad in (raw.replace(b'2 per cent',b'99 per cent'),raw.replace(b'cannot be deducted',b'can be deducted'),raw.replace(b'more than 50%',b'more than 20%'),raw+raw):
        try:parse_nt_payroll(bad)
        except ValueError:pass
        else:raise AssertionError('invalid NT payroll accepted')
    def blocked(*args):raise ValueError('robots denied')
    old=dict(good,status='ok',checked='previous',production_eligible=False)
    failed=nt_payroll(old,blocked,lambda:'attempt')
    assert failed['status']=='error' and failed['rows']==good['rows'] and failed['checked']=='previous'
    print('PASS NT employee payroll rate/scope and last-good retention')

NU_PAYROLL_RATE_URL='https://www.gov.nu.ca/sites/default/files/documents/2026-11/September_2026_Nunavut_Tax_Rate_Sheet_-_EN.pdf'
NU_PAYROLL_GUIDE_URL='https://www.gov.nu.ca/sites/default/files/documents/2025-10/payroll_guide_-_guide_to_payroll_tax_withholding_an.pdf'
NU_PAYROLL_SCOPE='employee normally working in Nunavut for same employer; all taxable remuneration; separate levy; no exemptions in conditional salary model'
def parse_nu_payroll_text(rate_pages,guide_pages):
    from decimal import Decimal
    if len(rate_pages)!=1 or not 2<=len(guide_pages)<=10:raise ValueError('NU PDF scope')
    rate=rate_pages[0]; guide=' '.join(guide_pages)
    y=qet_one(r'NUNAVUT TAX RATES (20\d{2}) As of September 3, 2026',rate)
    if y!='2026' or 'PAYROLL TAX RATES' not in rate:raise ValueError('NU rate sheet identity')
    a=qet_one(r'Nunavut imposes payroll taxes on the gross remuneration \(including all salary, wages, allowances, and other benefits\) of all employees who work in Nunavut\. The rate of tax is: [• ]*(\d+(?:\.\d+)?)% of taxable remuneration',rate)
    for phrase in ('Government of Nunavut Department of Finance','Guide to Payroll Tax Withholding and Reporting','not a substitute for the Act','Remuneration of less than $5,000 per annum earned in Nunavut if an employee normally works outside Nunavut','works more than one half of the employment term in the same position outside Nunavut','religious orders who have taken vows of poverty'):
        if phrase not in guide:raise ValueError('NU guide identity/scope')
    b=qet_one(r'Employers are required to withhold (\d+(?:\.\d+)?)% of gross remuneration paid from each employee at the time the employee is paid\.',guide)
    r=Decimal(a)/100
    if r!=Decimal(b)/100 or not 0<r<Decimal('0.1'):raise ValueError('NU rate conflict')
    return int(y),str(r)
def parse_nu_payroll(rate_raw,guide_raw):
    y,r=parse_nu_payroll_text(pdf_text(rate_raw),pdf_text(guide_raw))
    h=digest(rate_raw);g=digest(guide_raw)
    row=dict(region='NU',kind='territorial-employee-payroll-tax',rate=r,rate_year=y,source=NU_PAYROLL_RATE_URL,source_sha256=h,guide_source=NU_PAYROLL_GUIDE_URL,guide_sha256=g,scope=NU_PAYROLL_SCOPE,production_eligible=False)
    return dict(source=NU_PAYROLL_RATE_URL,sha256=h,guide_source=NU_PAYROLL_GUIDE_URL,guide_sha256=g,rate_year=y,rows=[row],scope=NU_PAYROLL_SCOPE,license='Derived numerical fact and provenance only; no PDF body reproduced',authority='Government of Nunavut Finance rate sheet and employer guide')
def nu_payroll(previous,checked,now):
    return state(previous,now,lambda:parse_nu_payroll(checked(NU_PAYROLL_RATE_URL,1000000),checked(NU_PAYROLL_GUIDE_URL,2000000)))
def nu_payroll_self_test():
    rate='NUNAVUT TAX RATES 2026 As of September 3, 2026 PAYROLL TAX RATES Nunavut imposes payroll taxes on the gross remuneration (including all salary, wages, allowances, and other benefits) of all employees who work in Nunavut. The rate of tax is: • 2% of taxable remuneration'
    guide=['Government of Nunavut Department of Finance Guide to Payroll Tax Withholding and Reporting not a substitute for the Act','Employers are required to withhold 2% of gross remuneration paid from each employee at the time the employee is paid. Remuneration of less than $5,000 per annum earned in Nunavut if an employee normally works outside Nunavut works more than one half of the employment term in the same position outside Nunavut religious orders who have taken vows of poverty']
    assert parse_nu_payroll_text([rate],guide)==(2026,'0.02')
    for bad in (rate.replace('2%','3%'),rate.replace('2026 As','2025 As'),rate+rate):
        try:parse_nu_payroll_text([bad],guide)
        except ValueError:pass
        else:raise AssertionError('invalid NU payroll rate accepted')
    def blocked(*args):raise ValueError('robots denied')
    old=dict(status='ok',checked='previous',rows=[{'rate':'0.02'}],production_eligible=False)
    failed=nu_payroll(old,blocked,lambda:'attempt')
    assert failed['status']=='error' and failed['rows']==old['rows'] and failed['checked']=='previous'
    print('PASS NU two-source payroll rate/scope and last-good retention')

# Publication discovery only: no inferred annual amounts or legal applicability.
NL_LITR_INDEX='https://www.assembly.nl.ca/legislation/sr/regulations/tableofregulations_i01-1.htm'
def nl_litr_title_years(label):
    m=re.fullmatch(r'Low Income Tax Reduction Regulations for the (20\d{2})(?: and (20\d{2}))? Taxation Years?',label,re.I)
    if not m:raise ValueError('NL LITR title')
    years=[int(y) for y in m.groups() if y]
    if len(years)==2 and years[1]!=years[0]+1:raise ValueError('NL LITR year sequence')
    return years
def parse_nl_litr_index(raw):
    from html.parser import HTMLParser
    source=raw.decode('cp1252',errors='replace')
    if not re.search(r'<title>\s*Table of Regulations\s*</title>',source,re.I) or 'Income Tax Act, 2000' not in qet_statute_text(source):raise ValueError('NL regulations index identity')
    class Links(HTMLParser):
        def __init__(self):super().__init__();self.href=None;self.parts=[];self.records={}
        def handle_starttag(self,tag,attrs):
            if tag=='a':self.href=dict(attrs).get('href');self.parts=[]
        def handle_data(self,data):
            if self.href:self.parts.append(data)
        def handle_endtag(self,tag):
            if tag!='a' or not self.href:return
            label=' '.join(''.join(self.parts).split())
            if label.casefold().startswith('low income tax reduction regulations'):
                years=nl_litr_title_years(label)
                url=urllib.parse.urljoin(NL_LITR_INDEX,self.href);p=urllib.parse.urlsplit(url)
                if p.scheme!='https' or p.hostname!='www.assembly.nl.ca' or p.username or p.password or p.port not in (None,443) or p.query or p.fragment or not re.fullmatch(r'/legislation/sr/regulations/rc[0-9]{6}\.htm',p.path,re.I):raise ValueError('NL LITR link identity')
                if url in self.records:raise ValueError('NL LITR duplicate link')
                self.records[url]={'title':label,'years':years,'url':url}
            self.href=None
    p=Links();p.feed(source);p.close()
    if not 1<=len(p.records)<=10:raise ValueError('NL LITR index coverage')
    return [p.records[k] for k in sorted(p.records)]
def nl_litr_discovery(previous,checked,now):
    def fetch():
        raw=checked(NL_LITR_INDEX,1000000);links=parse_nl_litr_index(raw);files=[]
        for link in links:
            body=checked(link['url'],1000000)
            source=body.decode('cp1252',errors='replace')
            titles=re.findall(r'<title[^>]*>(.*?)</title>',source,re.I|re.S)
            title=' '.join(titles[0].split()) if len(titles)==1 else ''
            match=re.fullmatch(r'NLR (\d{1,4}/\d{2}) - (.+) under the Income Tax Act, 2000',title,re.I)
            if not match or nl_litr_title_years(match[2])!=link['years'] or 'This is an official version.' not in qet_statute_text(source):raise ValueError('NL LITR document identity')
            item={**link,'regulation':match[1],'region':'NL','production_eligible':False,'effective_date':None}
            files.append(dict(file=link['url'],sha256=digest(body),source=NL_LITR_INDEX,data=item))
        return dict(source=NL_LITR_INDEX,sha256=digest(raw),files=files,latest_listed_year=max(y for x in links for y in x['years']),authority='Newfoundland and Labrador House of Assembly',license='Link, title, year and hash metadata only; no statutory body reproduced',scope='Low income tax reduction publication discovery only; absence from index is not proof of legal absence; no rates or applicability inferred')
    return state(previous,now,fetch)
def nl_litr_discovery_self_test():
    link='<a href="/Legislation/sr/Regulations/rc260018.htm">Low Income Tax Reduction Regulations for the 2025 and 2026 Taxation Years</a>'
    index=('<title>Table of Regulations</title>Income Tax Act, 2000 '+link).encode()
    doc=b'<title>NLR 18/26 - Low Income Tax Reduction Regulations for the 2025 and 2026 Taxation Years under the Income Tax Act, 2000</title>This is an official version.'
    def checked(u,n):return index if u==NL_LITR_INDEX else doc
    old=nl_litr_discovery({},checked,lambda:'test')
    assert old['status']=='ok' and old['latest_listed_year']==2026 and old['files'][0]['data']['years']==[2025,2026]
    assert old['production_eligible'] is False and old['files'][0]['data']['effective_date'] is None
    for bad in (index.replace(b'Table of Regulations',b'Other index'),index.replace(b'rc260018.htm',b'other.htm'),index.replace(b'2025 and 2026',b'2024 and 2026'),index+link.encode()):
        r=nl_litr_discovery(old,lambda u,n:bad if u==NL_LITR_INDEX else doc,lambda:'test')
        assert r['status']=='error' and r['files']==old['files']
    r=nl_litr_discovery(old,lambda u,n:index if u==NL_LITR_INDEX else doc.replace(b'2025 and 2026',b'2026 and 2027'),lambda:'test')
    assert r['status']=='error' and r['files']==old['files']

# Quebec prescription drug insurance tax-year reference, distinct from pharmacy charges and HSF.
QC_RAMQ_BULLETIN='https://cdn-contenu.quebec.ca/cdn-contenu/adm/min/finances/publications-adm/Bulletins/EN/BULEN_2026-9.pdf'
QC_RAMQ_SCOPE='Official announced calendar-year premium parameters only; no enrolment, exemption, household income or actual liability inferred'
def parse_qc_ramq_bulletin(raw):
    from decimal import Decimal
    pages=pdf_text(raw)
    candidates=[p for p in pages if 'Amount of the exemptions allowed for the purpose of calculating the premium payable under the PPDIP for 2026' in p and 'Household composition' in p]
    if len(candidates)!=1:raise ValueError('QC RAMQ table identity')
    t=candidates[0]
    if not re.search(r'December 10, 2026\s+2026-9',t):raise ValueError('QC RAMQ bulletin identity')
    maximum=qet_one(r'2026 calendar year, the maximum premium payable is \x24([\d,.]+) per adult',t)
    tier=qet_one(r'applies to the first \x24([\d ,]+) of income covered',t)
    table=t.split('Household composition',1)[1]
    labels=['1 adult, no children','1 adult, 1 child','1 adult, 2 or more children','2 adults, no children','2 adults, 1 child','2 adults, 2 or more children']
    exemptions=[int(qet_one(re.escape(label)+r'\s+(\d{1,3}[ ,]\d{3})(?!\d)',table).replace(' ','').replace(',','')) for label in labels]
    pairs=[]
    for ordinal in ('first','second'):
        m=qet_one(r'For 2026, the '+ordinal+r' contribution rate is ([\d.]+)%, in the case of a single person, and ([\d.]+)%',t)
        pairs.append([Decimal(x)/100 for x in m])
    cap=Decimal(maximum.replace(',',''));band=int(tier.replace(' ','').replace(',',''))
    if not 0<cap<10000 or not 0<band<100000 or not all(0<x<1000000 for x in exemptions) or not exemptions[0]<exemptions[1]<exemptions[2] or not exemptions[3]<exemptions[4]<exemptions[5] or not all(0<couple<single<Decimal('.5') for single,couple in pairs) or not all(a<b for a,b in zip(pairs[0],pairs[1])):raise ValueError('QC RAMQ parameter range')
    h=digest(raw)
    return {'source':QC_RAMQ_BULLETIN,'sha256':h,'authority':'Quebec Ministry of Finance information bulletin 2026-9','license':'Derived numerical facts only; no PDF body reproduced','scope':QC_RAMQ_SCOPE,'rows':[{'kind':'qc-ramq-annual-premium-parameters','region':'QC','year':2026,'publication_date':'2026-12-10','source':QC_RAMQ_BULLETIN,'source_sha256':h,'scope':QC_RAMQ_SCOPE,'production_eligible':False,'parameters':{'maximum_per_adult_CAD':str(cap),'first_band_CAD':str(band),'single_first_rate':str(pairs[0][0]),'couple_first_rate':str(pairs[0][1]),'single_second_rate':str(pairs[1][0]),'couple_second_rate':str(pairs[1][1]),**{k:str(v) for k,v in zip(('one_adult_no_children','one_adult_one_child','one_adult_two_plus_children','two_adults_no_children','two_adults_one_child','two_adults_two_plus_children'),exemptions)}}}]}
def qc_ramq_bulletin(previous,checked,now):
    return state(previous,now,lambda:parse_qc_ramq_bulletin(checked(QC_RAMQ_BULLETIN,4000000)))
def qc_ramq_bulletin_self_test():
    from unittest.mock import patch
    fixture='December 10, 2026 2026-9 2026 calendar year, the maximum premium payable is '+chr(36)+'777.50 per adult applies to the first '+chr(36)+'5 000 of income covered Amount of the exemptions allowed for the purpose of calculating the premium payable under the PPDIP for 2026 Household composition Amount of the exemption 1 adult, no children 20 360 1 adult, 1 child 33 010 1 adult, 2 or more children 37 315 2 adults, no children 33 010 2 adults, 1 child 37 315 2 adults, 2 or more children 41 295 For 2026, the first contribution rate is 8.07%, in the case of a single person, and 4.05% For 2026, the second contribution rate is 12.11%, in the case of a single person, and 6.06%'
    raw=b'%PDF-fixture'
    with patch(__name__+'.pdf_text',return_value=[fixture]):
        old=qc_ramq_bulletin({},lambda u,n:raw,lambda:'test')
    assert old['status']=='ok' and old['production_eligible'] is False
    p=old['rows'][0]['parameters']
    assert p=={'maximum_per_adult_CAD':'777.50','first_band_CAD':'5000','single_first_rate':'0.0807','couple_first_rate':'0.0405','single_second_rate':'0.1211','couple_second_rate':'0.0606','one_adult_no_children':'20360','one_adult_one_child':'33010','one_adult_two_plus_children':'37315','two_adults_no_children':'33010','two_adults_one_child':'37315','two_adults_two_plus_children':'41295'}
    for bad in (fixture.replace('December 10, 2026','December 10, 2025'),fixture.replace('1 adult, 1 child 33 010','1 adult, 1 child 10 010'),fixture.replace('12.11%','2.11%'),fixture.replace('2 adults, no children 33 010','missing'),fixture+' 1 adult, no children 20 360'):
        with patch(__name__+'.pdf_text',return_value=[bad]):
            failed=qc_ramq_bulletin(old,lambda u,n:raw,lambda:'test')
        assert failed['status']=='error' and failed['rows']==old['rows']
    def denied(*args):raise ValueError('robots denied')
    assert qc_ramq_bulletin(old,denied,lambda:'test')['status']=='error'
    print('PASS QC RAMQ 2026 annual parameters, scope and last-good retention')

# Publication monitoring: metadata changes enter the review ledger, never automatic rate promotion.
QC_SCHEDULE_K_INDEX='https://www.revenuquebec.ca/en/online-services/forms-and-publications/current-details/tp-1-v/'
QC_BULLETIN_PREFIX='https://cdn-contenu.quebec.ca/cdn-contenu/adm/min/finances/publications-adm/Bulletins/FR/'
def qc_bulletin_index(previous,checked,now):
    def fetch():
        from html import unescape
        raw=checked(QC_FINANCE_PUBLICATIONS,4000000);html=raw.decode('utf-8-sig')
        if not re.search(r'<title[^>]*>\s*Publications du ministère des Finances\s*\|\s*Gouvernement du Québec\s*</title>',html,re.I):raise ValueError('QC bulletin index identity')
        files={}
        for a in re.findall(r'<a\b[^>]*>.*?</a>',html,re.S|re.I):
            if not re.search(r'BULFR_20\d{2}-\d+\.pdf',a):continue
            url=unescape(qet_one(r'href="([^"]+)"',a))
            m=re.fullmatch(re.escape(QC_BULLETIN_PREFIX)+r'BULFR_(20\d{2})-([1-9]\d{0,2})\.pdf',url)
            if not m or url in files:raise ValueError('QC bulletin link identity/duplicate')
            title=re.sub(r'\s*\(PDF\s+[\d,.]+\s*(?:Ko|Mo)\)\s*\Z','',qet_statute_text(a))
            if not 3<=len(title)<=1500:raise ValueError('QC bulletin title')
            data={'bulletin_id':m[1]+'-'+m[2],'publication_year':int(m[1]),'title':title,'url':url,'region':'QC','production_eligible':False,'tax_year':None,'effective_date':None,'hash_kind':'link_metadata_not_document'}
            files[url]={'file':url,'source':QC_FINANCE_PUBLICATIONS,'sha256':digest(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()),'data':data}
        if not 1<=len(files)<=100:raise ValueError('QC bulletin index coverage')
        latest=max((r['data']['publication_year'],int(r['data']['bulletin_id'].split('-')[1])) for r in files.values())
        if previous.get('latest_bulletin') and tuple(map(int,previous['latest_bulletin'].split('-')))>latest:raise ValueError('QC bulletin publication regression')
        return {'source':QC_FINANCE_PUBLICATIONS,'sha256':digest(raw),'files':[files[k] for k in sorted(files)],'latest_bulletin':str(latest[0])+'-'+str(latest[1]),'scope':'Listed Finance bulletin metadata only; new or changed links require document and legal review; absence is not proof of nonpublication','license':'Link, title and metadata hash only','authority':'Quebec Ministry of Finance'}
    return state(previous,now,fetch)

def qc_schedule_k_discovery(previous,checked,now):
    def fetch():
        from html import unescape
        raw=checked(QC_SCHEDULE_K_INDEX,4000000);html=raw.decode('utf-8-sig');t=qet_statute_text(html)
        if not re.search(r'<title[^>]*>\s*Revenu Québec-\s*Income Tax Return, Schedules and Guide\s*</title>',html,re.I):raise ValueError('QC Schedule K index identity')
        year=int(qet_one(r'The documents listed on this page contain instructions for filing your income tax return for the (20\d{2}) taxation year\.',t))
        current=datetime.date.today().year
        if year not in (current-1,current) or year<previous.get('latest_listed_year',0):raise ValueError('QC Schedule K publication year')
        matches=[]
        for a in re.findall(r'<a\b[^>]*>.*?</a>',html,re.S|re.I):
            label=qet_statute_text(a)
            if not re.match(r'Schedule K\b',label):continue
            path=unescape(qet_one(r'href="([^"]+)"',a));decoded=urllib.parse.unquote(path)
            m=re.fullmatch(r'/documents/en/formulaires/tp/('+str(year)+r'-(?:0[1-9]|1[0-2]))/TP-1\.D\.K-V\(\1\)\.pdf',decoded)
            if not m or not re.match(r'Schedule K\s*[–—-]\s*Premium Payable Under the Québec Prescription Drug Insurance Plan\b',label):raise ValueError('QC Schedule K link identity')
            matches.append((urllib.parse.urljoin(QC_SCHEDULE_K_INDEX,path),m[1]))
        if len(matches)!=1:raise ValueError('QC Schedule K unique publication')
        url,edition=matches[0]
        pdf=checked(url,2000000);pages=pdf_text(pdf)
        if pages and pages[-1]=='':pages=pages[:-1]
        if not 1<=len(pages)<=12:raise ValueError('QC Schedule K page coverage')
        for i,p in enumerate(pages,1):
            if not re.search(r'TP-1\.D\.K-V\s*\('+re.escape(edition)+r'\)\s*'+str(i)+r'\s+of\s+'+str(len(pages))+r'\b',p):raise ValueError('QC Schedule K PDF identity')
        if 'premium payable under the québec prescription drug insurance plan' not in ' '.join(pages).lower():raise ValueError('QC Schedule K premium heading')
        data={'year':year,'edition':edition,'region':'QC','kind':'qc-schedule-k-publication','url':url,'pages':len(pages),'requested_year':current,'publication_status':'published' if year==current else 'pending','production_eligible':False,'effective_date':None,'hash_kind':'document_bytes'}
        return {'source':QC_SCHEDULE_K_INDEX,'sha256':digest(raw),'files':[{'file':url,'source':QC_SCHEDULE_K_INDEX,'sha256':digest(pdf),'data':data}],'latest_listed_year':year,'requested_year':current,'scope':'Official Schedule K publication discovery and PDF identity only; no annual rates, proration or eligibility inferred','license':'Link, edition, page count and PDF hash only','authority':'Revenu Quebec'}
    return state(previous,now,fetch)

def qc_finance_publication_bundle(old,checked,now):
    cache={}
    def get(url,limit):
        if url!=QC_FINANCE_PUBLICATIONS:return checked(url,limit)
        if 'raw' not in cache and 'error' not in cache:
            try:cache['raw']=checked(url,limit)
            except Exception as e:cache['error']=e
        if 'error' in cache:raise cache['error']
        if len(cache['raw'])>limit:raise ValueError('QC index bound')
        return cache['raw']
    return qc_finance_thresholds(old.get('qc_finance_thresholds',{}),get,now),qc_bulletin_index(old.get('qc_bulletin_index',{}),get,now)

def qc_publication_discovery_self_test():
    from unittest.mock import patch
    y=datetime.date.today().year;ed=str(y-1)+'-12'
    title='<title>Publications du ministère des Finances | Gouvernement du Québec</title>'
    link=lambda n:'<a href="'+QC_BULLETIN_PREFIX+'BULFR_'+str(n)+'.pdf">Fiscal bulletin (PDF 400 Ko)</a>'
    old_index=(title+link(str(y)+'-1')).encode()
    get=lambda b:lambda u,n:b
    a=qc_bulletin_index({},get(old_index),lambda:'test')
    assert a['status']=='ok' and len(a['files'])==1 and a['files'][0]['data']['tax_year'] is None
    b=qc_bulletin_index(a,get((title+link(str(y)+'-1')+link(str(y+1)+'-1')).encode()),lambda:'test')
    assert b['status']=='ok' and len(b['files'])==2 and b['latest_bulletin']==str(y+1)+'-1'
    for raw in (old_index+link(str(y)+'-1').encode(),old_index.replace(b'cdn-contenu.quebec.ca',b'other.example'),b'<title>other</title>'):
        q=qc_bulletin_index(a,get(raw),lambda:'test');assert q['status']=='error' and q['files']==a['files']
    assert qc_bulletin_index(b,get(old_index),lambda:'test')['status']=='error'
    def form(year,edition):
        return ('<title>Revenu Québec- Income Tax Return, Schedules and Guide</title>The documents listed on this page contain instructions for filing your income tax return for the '+str(year)+' taxation year. <a href="/documents/en/formulaires/tp/'+edition+'/TP-1.D.K-V%28'+edition+'%29.pdf">Schedule K – Premium Payable Under the Québec Prescription Drug Insurance Plan</a>').encode()
    f=form(y-1,ed)
    pages=lambda edition:['TP-1.D.K-V ('+edition+') 1 of 2 Premium payable under the Québec prescription drug insurance plan','TP-1.D.K-V ('+edition+') 2 of 2']
    with patch(__name__+'.pdf_text',return_value=pages(ed)):
        q=qc_schedule_k_discovery({},lambda u,n:f if u==QC_SCHEDULE_K_INDEX else b'%PDF-fixture',lambda:'test')
    assert q['status']=='ok' and q['files'][0]['data']['publication_status']=='pending'
    for bad in (f.replace(b'Schedule K',b'Schedule R'),f.replace(b'/documents/',b'https://other.example/documents/'),f+f):
        with patch(__name__+'.pdf_text',return_value=pages(ed)):
            result=qc_schedule_k_discovery(q,lambda u,n:bad if u==QC_SCHEDULE_K_INDEX else b'%PDF-fixture',lambda:'test')
        assert result['status']=='error' and result['files']==q['files']
    new_ed=str(y)+'-12';new_f=form(y,new_ed)
    with patch(__name__+'.pdf_text',return_value=pages(new_ed)):
        result=qc_schedule_k_discovery(q,lambda u,n:new_f if u==QC_SCHEDULE_K_INDEX else b'%PDF-new',lambda:'test')
    assert result['status']=='ok' and result['files'][0]['data']['publication_status']=='published'
    with patch(__name__+'.pdf_text',return_value=pages(ed)):
        assert qc_schedule_k_discovery(q,lambda u,n:new_f if u==QC_SCHEDULE_K_INDEX else b'%PDF-new',lambda:'test')['status']=='error'
    print('PASS QC bulletin and Schedule K publication discovery')

def refresh(previous,checked,robots,now,ua):
    old=previous or {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs={k:pool.submit(metadata,k,old.get(k,{}),checked,now) for k in DATASETS}
        f=pool.submit(freelancer,old.get('freelancer',{}),checked,now)
        mirror=pool.submit(law_repo_inventory,old.get('law_repo',{}),checked,now)
        fon=pool.submit(fon_rates,old.get('fon_rates',{}),checked,now)
        notices=pool.submit(taxtips_notices,old.get('taxtips_notices',{}),checked,now)
        qet_on=pool.submit(qet_statute,old.get('qet_on',{}),checked,now,'ON')
        qet_bc=pool.submit(qet_statute,old.get('qet_bc',{}),checked,now,'BC')
        qet_sk=pool.submit(qet_statute,old.get('qet_sk',{}),checked,now,'SK')
        cross=pool.submit(bracket_crosscheck,old.get('bracket_crosscheck',{}),checked,now)
        qc_finance=pool.submit(qc_finance_publication_bundle,old,checked,now)
        qc_fuel=pool.submit(qc_fuel_reference,old.get('qc_fuel_reference',{}),checked,now)
        mb_guide=pool.submit(mb_business_guide,old.get('mb_business_guide',{}),checked,now)
        nt_payroll_job=pool.submit(nt_payroll,old.get('nt_payroll',{}),checked,now)
        nu_payroll_job=pool.submit(nu_payroll,old.get('nu_payroll',{}),checked,now)
        nl_litr_job=pool.submit(nl_litr_discovery,old.get('nl_litr_discovery',{}),checked,now)
        ramq_job=pool.submit(qc_ramq_bulletin,old.get('qc_ramq_bulletin',{}),checked,now)
        schedule_k_job=pool.submit(qc_schedule_k_discovery,old.get('qc_schedule_k_discovery',{}),checked,now)
        gazette_jobs={k:pool.submit(gazette_notices,old.get(k,{}),checked,now,k) for k in GAZETTE_FEEDS}
        results={k:v.result() for k,v in jobs.items()}
        gst=pool.submit(gst_history,old.get('gst_history',{}),results['gst_hst'],robots,now,ua)
        workbooks=pool.submit(ontario_workbooks,old.get('ontario_workbooks',{}),results['ontario_personal_tax'],checked,now)
        laws=pool.submit(legis_index,old.get('law_index',{}),results['federal_laws_index'],checked,now)
        repo=mirror.result()
        sections=pool.submit(law_sections,old.get('law_sections',{}),repo,checked,now)
        results.update(freelancer=f.result(),gst_history=gst.result(),law_index=laws.result(),law_repo=repo,ontario_workbooks=workbooks.result(),law_sections=sections.result(),fon_rates=fon.result(),taxtips_notices=notices.result(),qet_on=qet_on.result(),qet_bc=qet_bc.result(),qet_sk=qet_sk.result(),bracket_crosscheck=cross.result(),qc_finance_thresholds=qc_finance.result()[0])
        results['qc_bulletin_index']=qc_finance.result()[1]
        results['qc_fuel_reference']=qc_fuel.result()
        results['mb_business_guide']=mb_guide.result()
        results['nt_payroll']=nt_payroll_job.result()
        results['nu_payroll']=nu_payroll_job.result()
        results['nl_litr_discovery']=nl_litr_job.result()
        results['qc_ramq_bulletin']=ramq_job.result()
        results['qc_schedule_k_discovery']=schedule_k_job.result()
        results.update({k:v.result() for k,v in gazette_jobs.items()})
    return results
