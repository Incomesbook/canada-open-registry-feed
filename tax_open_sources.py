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
 'eng/acts/C-44.xml':'federal-corporations'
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
        return dict(source='https://github.com/justicecanada/laws-lois-xml',commit=commit,documents={p:h for p,h,_ in results},rows=rows,sha256=digest(json.dumps({r['id']:r['sha256'] for r in rows},sort_keys=True).encode()),license='OGL-Canada',attribution='Department of Justice Canada; derived section index, not official reproduction',scope='Five selected federal Acts, all Section elements plus complete-document hashes; no automatic legal interpretation or eligibility',authority='official XML structural evidence')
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

def refresh(previous,checked,robots,now,ua):
    old=previous or {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs={k:pool.submit(metadata,k,old.get(k,{}),checked,now) for k in DATASETS}
        f=pool.submit(freelancer,old.get('freelancer',{}),checked,now)
        mirror=pool.submit(law_repo_inventory,old.get('law_repo',{}),checked,now)
        fon=pool.submit(fon_rates,old.get('fon_rates',{}),checked,now)
        notices=pool.submit(taxtips_notices,old.get('taxtips_notices',{}),checked,now)
        results={k:v.result() for k,v in jobs.items()}
        gst=pool.submit(gst_history,old.get('gst_history',{}),results['gst_hst'],robots,now,ua)
        workbooks=pool.submit(ontario_workbooks,old.get('ontario_workbooks',{}),results['ontario_personal_tax'],checked,now)
        laws=pool.submit(legis_index,old.get('law_index',{}),results['federal_laws_index'],checked,now)
        repo=mirror.result()
        sections=pool.submit(law_sections,old.get('law_sections',{}),repo,checked,now)
        results.update(freelancer=f.result(),gst_history=gst.result(),law_index=laws.result(),law_repo=repo,ontario_workbooks=workbooks.result(),law_sections=sections.result(),fon_rates=fon.result(),taxtips_notices=notices.result())
    return results
