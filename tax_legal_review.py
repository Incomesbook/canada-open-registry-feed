"""Review immutable federal legal change evidence. No automatic determination of legal effect."""
import collections,concurrent.futures,datetime,hashlib,json,os,pathlib,re,tempfile,urllib.parse,urllib.robotparser,urllib.error,xml.etree.ElementTree as ET
import tax_refresh as t
ROOT=pathlib.Path(__file__).resolve().parent
OUT=ROOT/'tax_legal_review.json'
BASE='https://raw.githubusercontent.com/justicecanada/laws-lois-xml/'
LIMS='{http://justice.gc.ca/lims}'
MAX_DOCUMENT=24000000
MAX_EVENTS_PER_RUN=160
MAX_BYTES_PER_RUN=200000000
def digest(b):return hashlib.sha256(b).hexdigest()
def text(x):return ' '.join(' '.join(x.itertext()).split())
def root_dates(root):return {k:v for k,v in root.attrib.items() if any(z in k.lower() for z in ('date','in-force','inforce'))}
def describe(raw,path,expected,targets):
    if hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()!=expected:raise ValueError('Git blob mismatch')
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('unsafe XML')
    root=ET.fromstring(raw)
    if root.tag not in ('Statute','Regulation'):raise ValueError('document root')
    lang='en' if path.startswith('eng/') else 'fr'
    if root.attrib.get('{http://www.w3.org/XML/1998/namespace}lang')!=lang:raise ValueError('document language')
    parents={child:parent for parent in root.iter() for child in parent} if targets else {}
    def structural(x):
        pieces=[]
        while x in parents:
            p=parents[x];pieces.append(x.tag+'['+str(list(p).index(x))+']');x=p
        return '/'.join(reversed(pieces))
    counts=collections.Counter();selected={};details={}
    for x in root.iter('Section'):
        fid=x.attrib.get(LIMS+'fid') or x.attrib.get(LIMS+'id')
        stable=bool(fid and re.fullmatch(r'[0-9]+',fid))
        key=path+'#'+(fid if stable else 'structure:'+structural(x)) if stable or targets else None
        h=digest(ET.tostring(x,encoding='utf-8'))
        txt=text(x);th=digest(txt.encode('utf-8'))
        counts[th]+=1
        if key in targets:
            if key in selected:raise ValueError('ambiguous target section')
            selected[key]={'xml_sha256':h,'text_sha256':th,'label':x.findtext('Label'),'heading':x.findtext('MarginalNote'),'dates':root_dates(x),'text':txt if len(txt)<=6000 else None,'text_chars':len(txt)}
        if th not in details:details[th]={'label':x.findtext('Label'),'heading':x.findtext('MarginalNote')}
    title=root.find('.//LongTitle')
    if title is None:title=root.find('.//ShortTitle')
    return {'blob':expected,'sha256':digest(raw),'bytes':len(raw),'title':text(title) if title is not None else None,'language':lang,'dates':root_dates(root),'text_sha256':digest(text(root).encode('utf-8')),'section_count':sum(counts.values()),'sections':counts,'section_details':details,'targets':selected}
def status(a,b,kind='document'):
    if a is None:return 'added_'+kind
    if b is None:return 'removed_'+kind
    if a['text_sha256']!=b['text_sha256']:return 'text_changed'
    return 'text_unchanged_xml_changed'
def identity(event):
    return digest(json.dumps(event,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode())
def review_doc(event,targets,fetch):
    path=event['key']
    if not re.fullmatch(r'(?:eng/(?:acts|regulations)|fra/(?:lois|reglements))/[^/\\?#]+\.xml',path) or '..' in path:raise ValueError('document path')
    versions=[]
    for side in ('before','after'):
        rec=event['evidence'].get(side+'_record')
        if event[side] is None:
            if rec is not None:raise ValueError('absent blob mismatch')
            versions.append(None);continue
        commit=event['version_'+side]['commit']
        if rec['path']!=path or rec['sha']!=event[side] or not re.fullmatch(r'[0-9a-f]{40}',commit) or not re.fullmatch(r'[0-9a-f]{40}',rec['sha']) or type(rec['size']) is not int or not 0<rec['size']<=MAX_DOCUMENT:raise ValueError('document identity')
        url=BASE+commit+'/'+urllib.parse.quote(path,safe='/,._-')
        raw=fetch(url,rec['size'])
        if len(raw)!=rec['size']:raise ValueError('document size mismatch')
        a=describe(raw,path,rec['sha'],targets);a['source']=url;versions.append(a)
    a,b=versions
    ac=a['sections'] if a else collections.Counter();bc=b['sections'] if b else collections.Counter()
    removed,added=ac-bc,bc-ac
    def records(diff,v):
        if not v:return []
        return [{'text_sha256':h,'count':n,**v['section_details'][h]} for h,n in sorted(diff.items())]
    def pub(v):
        return {k:x for k,x in v.items() if k not in ('sections','section_details','targets')} if v else None
    return {'classification':status(a,b),'before':pub(a),'after':pub(b),'removed_text_sections':sum(removed.values()),'added_text_sections':sum(added.values()),'section_delta':{'removed':records(removed,a),'added':records(added,b)},'target_sections':{k:{'before':a['targets'].get(k) if a else None,'after':b['targets'].get(k) if b else None} for k in sorted(targets)}}
def record(event,result):
    return {'event_id':event['id'],'event_sha256':identity(event),'source':event['source'],'key':event['key'],**result,'legal_effect':'not_determined','review_required':True,'production_eligible':False}
def build(snapshot,previous,fetch):
    events=snapshot['change_ledger']['events']
    if len({e['id'] for e in events})!=len(events):raise ValueError('duplicate events')
    old={x['event_id']:x for x in previous.get('records',[])};out={};tasks=[];budget=0
    docs={(e['key'],e['version_before'].get('commit'),e['version_after'].get('commit')):e for e in events if e['source']=='law_repo'}
    targets=collections.defaultdict(set)
    def parent(e):
        return (e['key'].split('#',1)[0],e['version_before'].get('commit'),e['version_after'].get('commit'))
    for e in events:
        if e['source']=='law_sections' and not e['key'].endswith('#document'):targets[parent(e)].add(e['key'])
    for e in events:
        p=old.get(e['id'])
        if p and p.get('event_sha256')==identity(e) and p.get('classification') not in ('fetch_error','deferred_budget','parent_unavailable','evidence_mismatch'):out[e['id']]=p
        elif e['source']=='law_repo':
            size=sum((e['evidence'].get(k+'_record') or {}).get('size',0) for k in ('before','after'))
            if len(tasks)>=MAX_EVENTS_PER_RUN or budget+size>MAX_BYTES_PER_RUN:out[e['id']]=record(e,{'classification':'deferred_budget'});continue
            budget+=size;tasks.append(e)
        elif e['source']!='law_sections':
            out[e['id']]=record(e,{'classification':'non_legislative_evidence_change','evidence_kind':e.get('evidence',{}).get('kind')})
    def work(e):
        try:return record(e,review_doc(e,targets[parent(e)],fetch))
        except Exception as exc:return record(e,{'classification':'fetch_error','error':type(exc).__name__+': '+str(exc)[:150]})
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for r in pool.map(work,tasks):out[r['event_id']]=r
    for e in events:
        if e['id'] in out:continue
        p=docs.get(parent(e));d=out.get(p['id'],{}) if p else {}
        if not d or d['classification'] in ('fetch_error','deferred_budget'):
            out[e['id']]=record(e,{'classification':'parent_unavailable'});continue
        if e['key'].endswith('#document'):
            a,b=d.get('before'),d.get('after')
            proof=all((v or {}).get('sha256')==e[side] for side,v in (('before',a),('after',b)))
        else:
            pair=d.get('target_sections',{}).get(e['key'],{});a,b=pair.get('before'),pair.get('after')
            proof=all((v or {}).get('xml_sha256')==e[side] for side,v in (('before',a),('after',b)))
        if not proof:
            out[e['id']]=record(e,{'classification':'evidence_mismatch','parent_event_id':p['id']});continue
        out[e['id']]=record(e,{'classification':status(a,b,'section' if not e['key'].endswith('#document') else 'document'),'before':a,'after':b,'parent_event_id':p['id']})
    rows=[out[e['id']] for e in events];counts=collections.Counter(x['classification'] for x in rows)
    incomplete=sum(counts[k] for k in ('fetch_error','deferred_budget','parent_unavailable','evidence_mismatch'))
    return {'schema':1,'checked':t.now(),'records':rows,'summary':{'events':len(rows),'classified':len(rows)-incomplete,'unresolved_evidence':incomplete,'classifications':dict(counts),'requested_bytes':budget,'legal_interpretation_complete':False,'production_eligible':False,'scope':'Verified XML and text comparison; changes in text, context, attributes or publication are not automatically changes in law or tax liability.'}}
def main():
    snapshot=json.loads((ROOT/'tax_snapshot.json').read_bytes());previous=json.loads(OUT.read_bytes()) if OUT.exists() else {}
    rp=urllib.robotparser.RobotFileParser()
    try:rp.parse(t.request('https://raw.githubusercontent.com/robots.txt',250000).decode().splitlines())
    except urllib.error.HTTPError as e:
        if e.code!=404:raise
        rp.parse(['User-agent: *','Allow: /'])
    def fetch(url,size):
        if not url.startswith(BASE) or not rp.can_fetch(t.UA,url):raise ValueError('robots/path policy')
        return t.request(url,size)
    result=build(snapshot,previous,fetch)
    raw=(json.dumps(result,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n').encode()
    if len(raw)>16000000:raise ValueError('legal review byte budget')
    with tempfile.NamedTemporaryFile(dir=ROOT,delete=False) as f:
        name=f.name;f.write(raw)
    os.replace(name,OUT)
    print(json.dumps(result['summary']))
def self_test():
    a=b'<Statute xml:lang="en"><Section><Label>1</Label><Text>Ten dollars</Text></Section></Statute>'
    b=a.replace(b'Ten dollars',b'Eleven dollars')
    def desc(raw):
        return describe(raw,'eng/acts/Test.xml',hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest(),set())
    x,y=desc(a),desc(b)
    assert status(x,y)=='text_changed' and sum((x['sections']-y['sections']).values())==1
    z=desc(a.replace(b'<Statute ',b'<Statute current-date="2026-12-11" '))
    assert status(x,z)=='text_unchanged_xml_changed'
    assert status(None,x)=='added_document'
    try:describe(a,'eng/acts/Test.xml','0'*40,set())
    except ValueError:pass
    else:raise AssertionError('hash mismatch')
    print('PASS immutable blob identity, exact text comparison, metadata-only distinction')
if __name__=='__main__':
    import sys
    if '--test' in sys.argv:self_test()
    else:main()
