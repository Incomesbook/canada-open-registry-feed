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
def main():
    raw=(ROOT/'tax_snapshot.json').read_bytes();out=encode(compact(raw))
    with tempfile.NamedTemporaryFile(dir=ROOT,delete=False) as f:
        name=f.name;f.write(out)
    os.replace(name,ROOT/'tax_result.json')
    assert (ROOT/'tax_result.json').read_bytes()==out
    print(json.dumps({'compact_bytes':len(out),'full_bytes':len(raw),'reduction_pct':round(100*(1-len(out)/len(raw)),2),'full_sha256':sha(raw)}))
def self_test():
    d={'schema':1,'production_eligible':False,'checked':'fixture','source_count':1,'calcbloc':{'status':'ok','tables':[]},'open_sources':{},'change_ledger':{'schema':1,'events':[],'last_good_inventory':{},'summary':{'pending_changes':0,'tracked_sources':0,'tracked_items':0}}}
    raw=json.dumps(d).encode();o=compact(raw)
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
