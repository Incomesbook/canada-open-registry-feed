"""Compact public tax result for lightweight clients. Full evidence remains in the existing snapshot."""
import hashlib,json,pathlib,tempfile,os,sys
ROOT=pathlib.Path(__file__).resolve().parent
MAX_RESULT=131072
def sha(raw):return hashlib.sha256(raw).hexdigest()
def compact(raw):
    d=json.loads(raw)
    if d['schema']!=1 or d['production_eligible'] is not False:raise ValueError('snapshot schema')
    c=d['calcbloc'];q=d['change_ledger'];s=q['summary']
    if q['schema']!=1 or s['pending_changes']!=len(q['events']):raise ValueError('ledger schema')
    if s['tracked_sources']!=len(q['last_good_inventory']) or s['tracked_items']!=sum(map(len,q['last_good_inventory'].values())):raise ValueError('ledger coverage')
    sources={}
    for k,v in d['open_sources'].items():
        sources[k]={**{key:v.get(key) for key in ('status','checked','error','source','license','scope')},'rows':len(v.get('rows',[])),'files':len(v.get('files',[])),'resources':len(v.get('resources',[]))}
    latest=[]
    fon=d['open_sources'].get('fon_rates',{})
    if fon.get('status')=='ok':
        for f in fon['files']:
            if not f['file'].startswith('stat/'):continue
            v=f['data'];latest.append({'category':v['tax']['key'],'region':v['region'],'year':v['years'][-1],'federal_rate':v['rates']['f'][-1],'regional_rate':v['rates']['p'][-1],'combined_rate':v['rates']['t'][-1]})
    rss=d['open_sources'].get('taxtips_notices',{})
    return {'schema':1,'checked':d['checked'],'source_count':d['source_count'],'full_evidence':{'path':'tax_snapshot.json','bytes':len(raw),'sha256':sha(raw)},'calcbloc':{'status':c['status'],'checked':c.get('checked'),'years':c.get('years',[]),'tables':len(c.get('tables',[])),'rows':sum(len(t['rows']) for t in c.get('tables',[]))},'sources':sources,'change_summary':s,'fon_latest':{'status':fon.get('status','unavailable'),'build_date':fon.get('build_date'),'year':fon.get('latest_year'),'month':fon.get('latest_month'),'rates':latest,'attribution':fon.get('attribution'),'scope':'Published annual references only; not QET, tax eligibility or a personal tax result'},'taxtips':{'status':rss.get('status','unavailable'),'current_feed_count':rss.get('current_feed_count',0),'archived_notices':len(rss.get('files',[])),'source':rss.get('source'),'scope':'Editorial links and dates only'},'decision_ready':False,'production_eligible':False}
def encode(d):
    raw=(json.dumps(d,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n').encode('utf-8')
    if len(raw)>MAX_RESULT:raise ValueError('compact payload exceeds budget')
    return raw

# Fixed page names; unchanged pages retain identical bytes. Historical versions live in Git.
PAGE_ROWS=100
PAGE_BYTES=524288
CLIENT_BYTES=2000000
def raw_json(d):return (json.dumps(d,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n').encode('utf-8')
def atomic_bytes(path,raw):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        name=f.name;f.write(raw)
    os.replace(name,path)
def legal_review_manifest(d):
    path=ROOT/'tax_legal_review.json'
    if not path.exists():return None,{}
    import tax_legal_review as review
    raw=path.read_bytes().replace(b'\r\n',b'\n')
    if len(raw)>16000000:raise ValueError('review size')
    r=json.loads(raw);events=d['change_ledger']['events']
    records={x['event_id']:x for x in r['records']}
    if r['schema']!=1 or len(records)!=len(r['records']) or set(records)!={x['id'] for x in events}:
        return None,{}
    if any(records[e['id']]['event_sha256']!=review.identity(e) or records[e['id']]['production_eligible'] is not False or records[e['id']]['legal_effect']!='not_determined' for e in events):
        raise ValueError('review identity')
    summary=r['summary']
    if summary['events']!=len(events) or summary['legal_interpretation_complete'] is not False or summary['production_eligible'] is not False:
        raise ValueError('review summary')
    return {**summary,'checked':r['checked'],'path':'tax_legal_review.json','bytes':len(raw),'sha256':sha(raw)},records

def client_files(d,review=None):
    import re
    parts={};index={};hot={}
    def add(key,rows):
        if not re.fullmatch(r'[a-z_]{1,60}',key) or not isinstance(rows,list) or len(rows)>100000:raise ValueError('detail collection')
        pages=[]
        for start in range(0,len(rows),PAGE_ROWS):
            records=rows[start:start+PAGE_ROWS]
            raw=raw_json(records)
            if len(raw)>PAGE_BYTES:raise ValueError('detail page exceeds byte budget: '+key)
            path='tax_details/'+key+'/'+str(start//PAGE_ROWS)+'.json'
            parts[path]=raw
            pages.append({'path':path,'offset':start,'count':len(records),'bytes':len(raw),'sha256':sha(raw)})
        index[key]={'total':len(rows),'pages':pages}
    for k,v in d['open_sources'].items():
        fields=[x for x in ('rows','files','resources') if x in v]
        if len(fields)>1:raise ValueError('ambiguous detail')
        field=fields[0] if fields else None;rows=v.get(field,[]) if field else []
        add(k,rows)
        hot[k]={**{a:b for a,b in v.items() if a not in ('rows','files','resources')},'detail_field':field}
        if field:hot[k][field]=rows if k=='ontario_workbooks' else []
    add('change_events',[{**e,**({'automated_review':{k:review[e['id']].get(k) for k in ('classification','legal_effect','review_required','production_eligible','parent_event_id','error','removed_text_sections','added_text_sections')}} if review and e['id'] in review else {})} for e in d['change_ledger']['events']])
    client={'schema':1,'checked':d['checked'],'source_count':d['source_count'],'production_eligible':False,'calcbloc':d['calcbloc'],'open_sources':hot,'detail_index':index,'change_summary':d['change_ledger']['summary']}
    raw=raw_json(client)
    if len(raw)>CLIENT_BYTES:raise ValueError('hot client size budget')
    return raw,parts
def main():
    raw=(ROOT/'tax_snapshot.json').read_bytes().replace(b'\r\n',b'\n');d=json.loads(raw);result=compact(raw)
    legal,review=legal_review_manifest(d)
    result['legal_review']=legal
    result['qet_statutes']={k:{'status':v.get('status'),'checked':v.get('checked'),'error':v.get('error'),'rows':v.get('rows',[]) if v.get('status')=='ok' else []} for k,v in d['open_sources'].items() if k in ('qet_on','qet_bc','qet_sk')}
    result['bracket_crosscheck']={k:v for k,v in d['open_sources'].get('bracket_crosscheck',{}).items() if k in ('status','checked','error','source','sha256','rows','scope')}
    result['qc_finance_thresholds']={k:v for k,v in d['open_sources'].get('qc_finance_thresholds',{}).items() if k in ('status','checked','error','source','sha256','rows','scope','latest_year')}
    result['nt_payroll']={k:v for k,v in d['open_sources'].get('nt_payroll',{}).items() if k in ('status','checked','error','source','sha256','rows','scope','production_eligible')}
    if result['nt_payroll'].get('status')!='ok':result['nt_payroll']['rows']=[]
    result['nu_payroll']={k:v for k,v in d['open_sources'].get('nu_payroll',{}).items() if k in ('status','checked','error','source','sha256','guide_source','guide_sha256','rate_year','rows','scope','production_eligible')}
    if result['nu_payroll'].get('status')!='ok':result['nu_payroll']['rows']=[]
    client,parts=client_files(d,review)
    result['client']={'path':'tax_client.json','bytes':len(client),'sha256':sha(client)}
    out=encode(result)
    for path,data in parts.items():
        target=ROOT/path
        if not target.exists() or target.read_bytes()!=data:atomic_bytes(target,data)
    atomic_bytes(ROOT/'tax_client.json',client)
    print(json.dumps({'client_bytes':len(client),'detail_pages':len(parts),'detail_bytes':sum(map(len,parts.values()))}))
    with tempfile.NamedTemporaryFile(dir=ROOT,delete=False) as f:
        name=f.name;f.write(out)
    os.replace(name,ROOT/'tax_result.json')
    assert (ROOT/'tax_result.json').read_bytes()==out
    print(json.dumps({'compact_bytes':len(out),'full_bytes':len(raw),'reduction_pct':round(100*(1-len(out)/len(raw)),2),'full_sha256':sha(raw)}))
def self_test():
    d={'schema':1,'production_eligible':False,'checked':'fixture','source_count':1,'calcbloc':{'status':'ok','tables':[]},'open_sources':{},'change_ledger':{'schema':1,'events':[],'last_good_inventory':{},'summary':{'pending_changes':0,'tracked_sources':0,'tracked_items':0}}}
    raw=json.dumps(d).encode();o=compact(raw)
    client,pages=client_files(d);assert json.loads(client)['detail_index']['change_events']['total']==0 and not pages
    d['open_sources']['fixture']={'rows':[{'x':i} for i in range(201)],'status':'ok'}
    client,pages=client_files(d);idx=json.loads(client)['detail_index']['fixture'];assert idx['total']==201 and len(idx['pages'])==3
    assert all(sha(pages[x['path']])==x['sha256'] for x in idx['pages'])
    assert len(json.loads(client)['open_sources']['fixture']['rows'])==0
    assert not o['decision_ready'] and not o['production_eligible'] and o['full_evidence']['sha256']==sha(raw)
    d['change_ledger']['summary']['pending_changes']=1
    try:compact(json.dumps(d).encode())
    except ValueError:pass
    else:raise AssertionError('invalid count accepted')
    try:encode({'large':'x'*MAX_RESULT})
    except ValueError:pass
    else:raise AssertionError('size budget not enforced')
    print('PASS compact schema, integrity, fail-closed, size budget')
if __name__=='__main__':
    if '--test' in sys.argv:self_test()
    else:main()
