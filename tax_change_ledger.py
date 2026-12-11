"""Durable evidence change queue. A changed source never implies a changed legal obligation."""
import hashlib,json
def digest(v):
    return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
def inventory(snapshot):
    out={}
    c=snapshot.get('calcbloc',{})
    if c.get('status')=='ok':
        out['calcbloc']={str(t['year'])+'/'+t['region']:t['sha256'] for t in c['tables']}
    for k,v in snapshot.get('open_sources',{}).items():
        if v.get('status')!='ok':continue
        if k=='law_repo':out[k]={r['path']:r['sha'] for r in v['rows']}
        elif k=='law_index':out[k]={r['kind']+'/'+r['id']+'/'+r['language']:digest({a:b for a,b in r.items() if a!='current_to'}) for r in v['rows']}
        elif k=='freelancer':out[k]={r['file']:r['sha256'] for r in v['files']}
        elif 'resources' in v:out[k]={r['id']:digest(r) for r in v['resources']}
        elif 'rows' in v:out[k]={'dataset':v['sha256']}
    return out
def build(previous,current):
    old=previous.get('change_ledger',{})
    if old and old.get('schema')!=1:raise ValueError('unknown ledger schema')
    before=old.get('last_good_inventory',inventory(previous))
    after=inventory(current)
    events=list(old.get('events',[]))
    if len({e['id'] for e in events})!=len(events):raise ValueError('duplicate change events')
    pending={e['id'] for e in events}
    baseline=set(old.get('baseline_sources',before))
    merged=dict(before)
    for source,items in sorted(after.items()):
        if source not in before:
            baseline.add(source)
        else:
            prior=before[source]
            for key in sorted(set(prior)|set(items)):
                a,b=prior.get(key),items.get(key)
                if a==b:continue
                item={'source':source,'key':key,'before':a,'after':b,'change':'added' if a is None else 'removed' if b is None else 'modified'}
                # Include previous ledger head to preserve repeated A->B transitions after reversals.
                ident=digest([item,current['checked']])
                if ident in pending:continue
                events.append(dict(item,id=ident,detected=current['checked'],status='review_required',production_eligible=False));pending.add(ident)
        merged[source]=items
    all_sources={'calcbloc':current.get('calcbloc',{}),**current.get('open_sources',{})}
    unavailable=sorted(k for k,v in all_sources.items() if v.get('status')!='ok')
    return dict(schema=1,checked=current['checked'],baseline_sources=sorted(baseline),last_good_inventory=merged,events=events,summary={'tracked_sources':len(merged),'tracked_items':sum(map(len,merged.values())),'pending_changes':len(events),'unavailable_sources':unavailable,'baseline_legal_interpretation_complete':False,'decision_ready':False,'status':'review_required' if events else 'coverage_unproven','production_eligible':False})
def self_test():
    a={'checked':'a','calcbloc':{'status':'ok','tables':[{'year':2026,'region':'FED','sha256':'a'}]},'open_sources':{}}
    b={'checked':'b','calcbloc':{'status':'ok','tables':[{'year':2026,'region':'FED','sha256':'b'}]},'open_sources':{}}
    q=build(a,b);assert q['summary']['pending_changes']==1 and not q['summary']['decision_ready']
    b['change_ledger']=q
    c={'checked':'c','calcbloc':{'status':'error'},'open_sources':{}}
    r=build(b,c);assert r['events']==q['events'] and r['last_good_inventory']==q['last_good_inventory']
    c['change_ledger']=r
    d={'checked':'d','calcbloc':{'status':'ok','tables':[{'year':2026,'region':'FED','sha256':'a'}]},'open_sources':{}}
    z=build(c,d);assert len(z['events'])==2
    d['change_ledger']=z
    assert build(d,d)['events']==z['events']
    print('PASS change, error retention, reversal, idempotence, fail-closed')
if __name__=='__main__':self_test()
