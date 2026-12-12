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
        elif 'files' in v:out[k]={r['file']:r['sha256'] for r in v['files']}
        elif 'resources' in v:out[k]={r['id']:digest(r) for r in v['resources']}
        elif k=='law_sections':out[k]={r['id']:r['sha256'] for r in v['rows']}
        elif 'rows' in v:out[k]={'dataset':v['sha256']}
    return out
def records(snapshot,source):
    if source=='calcbloc':return {str(t['year'])+'/'+t['region']:t for t in snapshot.get('calcbloc',{}).get('tables',[])}
    v=snapshot.get('open_sources',{}).get(source,{})
    if source=='law_repo':return {r['path']:r for r in v.get('rows',[])}
    if source=='law_index':return {r['kind']+'/'+r['id']+'/'+r['language']:r for r in v.get('rows',[])}
    if source=='law_sections':return {r['id']:r for r in v.get('rows',[])}
    if 'files' in v:return {r['file']:r for r in v['files']}
    if 'resources' in v:return {r['id']:r for r in v['resources']}
    if 'rows' in v:return {'dataset':v}
    return {}
def version(snapshot,source):
    v=snapshot.get('calcbloc',{}) if source=='calcbloc' else snapshot.get('open_sources',{}).get(source,{})
    return {k:v.get(k) for k in ('commit','checked','source','sha256','metadata_modified') if v.get(k) is not None}
def compare_records(a,b):
    from collections import Counter
    def counts(rr):
        by={digest(x):x for x in rr};return Counter(digest(x) for x in rr),by
    ca,aa=counts(a);cb,bb=counts(b)
    return {'removed':[{'record':aa[k],'count':n} for k,n in sorted((ca-cb).items())],
            'added':[{'record':bb[k],'count':n} for k,n in sorted((cb-ca).items())]}
def evidence_delta(source,old,new):
    a=old or {};b=new or {}
    if source=='calcbloc':
        # Complete record-level multiset diff, with source and dates retained.
        return {'kind':'tax_records','delta':compare_records(a.get('rows',[]),b.get('rows',[]))}
    if source=='ontario_workbooks':
        def cells(w):return [{**c,'sheet':s['name']} for s in w.get('sheets',[]) for c in s['cells']]
        return {'kind':'workbook_cells','delta':compare_records(cells(a),cells(b)),'before_tables':a.get('tables',[]),'after_tables':b.get('tables',[])}
    if source in ('law_sections','law_repo','law_index'):
        return {'kind':'legislative_evidence','before_record':old,'after_record':new,'legal_effect':'not_determined'}
    if source=='freelancer':
        return {'kind':'source_json','before_data':a.get('data'),'after_data':b.get('data')}
    if source=='gst_history':
        return {'kind':'historical_table','delta':compare_records(a.get('rows',[]),b.get('rows',[]))}
    return {'kind':'resource_metadata','before_record':old,'after_record':new}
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
    section_baselines=dict(old.get('section_baselines',{}))
    # The first observation of an intentionally newly monitored document is a baseline,
    # not evidence that each section was newly enacted. Whole-law changes remain in law_repo.
    old_docs=previous.get('open_sources',{}).get('law_sections',{}).get('documents',{})
    new_section_source=current.get('open_sources',{}).get('law_sections',{})
    new_docs=new_section_source.get('documents',{}) if new_section_source.get('status')=='ok' else {}
    prior_paths={key.split('#',1)[0] for key in before.get('law_sections',{})}
    new_paths=set(new_docs)-set(old_docs)-prior_paths-set(section_baselines)
    new_paths={p for p in new_paths if p+'#document' in after.get('law_sections',{})}
    for path in sorted(new_paths):
        section_baselines[path]={'checked':current['checked'],'commit':new_section_source.get('commit'),'blob':new_docs[path],'records':sum(key.startswith(path+'#') for key in after['law_sections']),'legal_effect':'not_determined'}
    for source,items in sorted(after.items()):
        if source not in before:
            baseline.add(source)
        else:
            prior=before[source]
            left,right=records(previous,source),records(current,source)
            for key in sorted(set(prior)|set(items)):
                a,b=prior.get(key),items.get(key)
                if a==b:continue
                if source=='law_sections' and a is None and key.split('#',1)[0] in new_paths:continue
                item={'source':source,'key':key,'before':a,'after':b,'change':'added' if a is None else 'removed' if b is None else 'modified'}
                # Include previous ledger head to preserve repeated A->B transitions after reversals.
                ident=digest([item,current['checked']])
                if ident in pending:continue
                events.append(dict(item,id=ident,detected=current['checked'],status='review_required',production_eligible=False,version_before=version(previous,source),version_after=version(current,source),evidence=evidence_delta(source,left.get(key),right.get(key))));pending.add(ident)
        merged[source]=items
    all_sources={'calcbloc':current.get('calcbloc',{}),**current.get('open_sources',{})}
    unavailable=sorted(k for k,v in all_sources.items() if v.get('status')!='ok')
    return dict(schema=1,checked=current['checked'],baseline_sources=sorted(baseline),section_baselines=section_baselines,last_good_inventory=merged,events=events,summary={'tracked_sources':len(merged),'tracked_items':sum(map(len,merged.values())),'pending_changes':len(events),'unavailable_sources':unavailable,'baseline_legal_interpretation_complete':False,'decision_ready':False,'status':'review_required' if events else 'coverage_unproven','production_eligible':False})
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
    assert 'evidence' in z['events'][-1]
    m=build(d,dict(d,checked='e',open_sources={'ontario_workbooks':{'status':'ok','files':[{'file':'x','sha256':'a'}]}}))
    assert m['summary']['tracked_sources']==2 and m['summary']['pending_changes']==2
    assert compare_records([{'v':1},{'v':1}],[{'v':1},{'v':2}])['removed'][0]['count']==1
    # Scope expansion versus a real section addition in an already monitored document.
    p='eng/acts/old.xml';n='eng/regulations/new.xml'
    def legal(stamp,docs,rows,repo):
        return {'checked':stamp,'open_sources':{'law_sections':{'status':'ok','documents':docs,'rows':[{'id':key,'path':key.split('#',1)[0],'sha256':h} for key,h in rows.items()]},'law_repo':{'status':'ok','rows':[{'path':k,'sha':v} for k,v in repo.items()]}}}
    l=legal('l',{p:'a'},{p+'#document':'a',p+'#1':'a'},{p:'a',n:'a'})
    r=legal('r',{p:'b',n:'b'},{p+'#document':'b',p+'#1':'a',p+'#2':'b',n+'#document':'b',n+'#1':'b'},{p:'b',n:'b'})
    x=build(l,r)
    assert x['section_baselines'][n]['records']==2
    assert not any(e['source']=='law_sections' and e['key'].startswith(n+'#') for e in x['events'])
    assert any(e['source']=='law_sections' and e['key']==p+'#2' for e in x['events'])
    assert any(e['source']=='law_repo' and e['key']==n for e in x['events'])
    r['change_ledger']=x
    s=legal('s',{p:'b',n:'c'},{p+'#document':'b',p+'#1':'a',p+'#2':'b',n+'#document':'c',n+'#2':'c'},{p:'b',n:'c'})
    y=build(r,s)
    assert any(e['source']=='law_sections' and e['key']==n+'#1' and e['change']=='removed' for e in y['events'])
    assert any(e['source']=='law_sections' and e['key']==n+'#2' and e['change']=='added' for e in y['events'])
    assert y['section_baselines']==x['section_baselines'] and y['events'][:len(x['events'])]==x['events']
    print('PASS change, error retention, reversal, idempotence, record delta, new source/document baseline, fail-closed')
if __name__=='__main__':self_test()
