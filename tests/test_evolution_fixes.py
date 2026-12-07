"""Regression boundaries for the eleven inventory evolution audit corrections."""
import datetime as dt
import http.client
import json
import math
import threading
from urllib.parse import urlencode

import polars as pl

from src import evolution as evo


def stock(month=6, *, batch='dhaka1001BA0626-220.000-160.000', material='1001', status='Actionable', plan='Sales push', amount=1000.0, rsl='6M–10M', **extra):
    return {'report_date': dt.date(2026, month, 28), 'batch_index': batch,
            'Town': 'Dhaka', 'Brand Name': 'Brand A', 'parent_material_code': '101',
            'Material Code': material, 'material_desc': 'Pack '+material, 'Batch code': 'BA0626',
            'mitigation_status': status, 'action_plan': plan, 'rsl_group': rsl,
            'total_closing_stock_bdt': amount, 'total_closing_stock_kl': amount/100,
            'exposure_bdt': amount/2, 'exposure_kl': amount/200,
            'lnd_fc_bdt': amount/4, 'lnd_fc_kl': amount/400, **extra}


def prepared(rows):
    return evo.Prepared(evo._normalise(pl.DataFrame(rows)), None)


def total(payload, month):
    return sum(x['value'] for x in payload['links'] if x['source']==f'month:M{month}')


def test_stock_inclusion_all_categories_and_transitions():
    for unit,scale in [('bdt',1),('kl',10)]:
        check_stock_inclusion(unit,scale)


def check_stock_inclusion(unit,scale):
    rows=[stock(m, status=s) for m,s in [(6,'Good stock'),(7,'Actionable'),(8,'unknown')]]
    prep=prepared(rows)
    graph=evo.build_lens(prep,evo.LENS_BY_ID['stock'],unit)
    assert [total(graph,j) for j in (1,2,3)]==[1000*scale]*3
    assert graph['metadata']['lens']['included_good_stock_policy']=='included'
    assert not any(x['kind']=='added' for x in graph['nodes'])
    assert {x.get('category') for x in graph['nodes'] if x['kind']=='category'}=={'classification_conflict','sales_push','unclassified'}
    exposure=evo.build_lens(prep,evo.LENS_BY_ID['exposure'],unit)
    assert [total(exposure,j) for j in (1,2,3)]==[500*scale]*3
    selected=evo.build_selection_path(prep,evo.LENS_BY_ID['stock'],unit,{},[{'node':'category:M1:classification_conflict'}])
    assert total(selected,1)==1000*scale


def test_selected_facts_preserve_material_category_and_other_metrics():
    prep=prepared([stock(status='Good stock',batch='good',material='1002',amount=2600),
                   stock(plan='Strategic',amount=2470)])
    facts=evo.selected_facts(prep,evo.LENS_BY_ID['stock'],'bdt',{},[{'node':'category:M1:strategic_misc'}])
    assert {r['material_code'] for r in facts['rows']}=={'1001'}
    assert {r['category'] for r in facts['rows']}=={'Actionable'}
    assert facts['facts']['total']['m'][0][2]==[2470,1235,617.5]
    assert facts['facts']['total_kl']['m'][0][2]==[24.7,12.35,6.175]
    # No parent-wide scaling can insert the unselected Good batch.
    assert len(facts['facts']['facets'])==1


def test_selected_facts_blended_nested_and_tiny_shares():
    prep=prepared([stock(m,plan='Sales push + Rotation',amount=1000) for m in (6,7)])
    path=[{'node':'category:M1:sales_push'}, {'node':'category:M1:rsl:6M–10M'}]
    facts=evo.selected_facts(prep,evo.LENS_BY_ID['stock'],'bdt',{},path)
    first=[r for r in facts['rows'] if r['j']==0]
    assert {r['mit'] for r in first}=={'sales_push'}
    assert sum(r['total_closing_stock_bdt'] for r in first)==500
    assert sum(r['exposure_bdt'] for r in first)==250
    # Below the hover floor, exact facts still contain each contributor.
    tiny=prepared([stock(batch='tiny',amount=20),stock(batch='large',amount=1000)])
    result=evo.selected_facts(tiny,evo.LENS_BY_ID['stock'],'bdt',{},[{'node':'category:M1:sales_push'}])
    assert sum(r['total_closing_stock_bdt'] for r in result['rows'])==1020
    assert len(result['rows'])==2


def test_historical_details_include_months_outside_dashboard_window():
    prep=prepared([stock(1),stock(4),stock(10)])
    selected=evo.selected_facts(prep,evo.LENS_BY_ID['stock'],'bdt',{},[{'node':'category:M1:sales_push'}])
    assert selected['snapshot']=='2026-01-28'
    assert selected['snapshotIndex']==0
    assert selected['facts']['labels']==['Jan 2026','Apr 2026','Oct 2026']
    assert selected['facts']['total']['m'][0][2][0]==1000


def test_canonical_history_current_fields_unknown_labels_and_monthly_cutoff():
    prep=prepared([stock(6,status='Good stock',mitigation_status_category='Actionable',action_plan='Rotation',action_plan_remarks='Sales push'),
                   stock(7,status='unknown not actionable label')])
    assert prep.frame['mit'].to_list()==['classification_conflict','unclassified']
    assert prep.frame['category'].to_list()==['Classification conflict','Unclassified']
    current=prepared([stock(6,plan='Rotation',action_plan_remarks='Sales push')])
    assert current.frame['mit'][0]=='rotation'
    rows=[stock(6,amount=100,report_date=dt.date(2026,6,15)),stock(6,amount=200)]
    prep=prepared(rows)
    assert prep.dates==[dt.date(2026,6,28)]
    assert total(evo.build_lens(prep,evo.LENS_BY_ID['stock'],'bdt'),1)==200
    early=prep.scoped({},dt.date(2026,6,20))
    assert early.dates==[dt.date(2026,6,15)]
    assert total(evo.build_lens(early,evo.LENS_BY_ID['stock'],'bdt'),1)==100


def test_canonical_history_duplicate_files_deduplicate_or_fail_conflict(tmp_path):
    history=tmp_path/'history'
    history.mkdir()
    raw=pl.DataFrame([stock()])
    raw.write_excel(history/'one.xlsx')
    raw.write_excel(history/'two.xlsx')
    loaded=evo.load_history(history,tmp_path/'parsed')
    assert loaded.height==1
    # Change the authoritative second file, leaving the first snapshot intact.
    pl.DataFrame([stock(amount=2000)]).write_parquet(history/'two.parquet')
    try:
        evo.load_history(history,tmp_path/'parsed')
    except ValueError as error:
        assert 'Conflicting saved reports' in str(error)
    else:
        raise AssertionError('Conflicting snapshots were silently summed')


def test_cache_manifest_parquet_only_replacement_invalidates_both_layers(tmp_path,monkeypatch):
    import gzip

    history=tmp_path/'history'
    history.mkdir()
    monkeypatch.setenv('FSNE_CACHE_DIR',str(tmp_path/'parsed'))
    raw=pl.DataFrame([stock()])
    workbook=history/'saved.xlsx'
    raw.write_excel(workbook)
    raw.write_parquet(workbook.with_suffix('.parquet'))
    stat=workbook.stat()
    before=evo.ensure(history,None,tmp_path/'graphs','stock','bdt')
    assert total(json.loads(gzip.decompress(before.read_bytes())),1)==1000
    raw.with_columns(pl.col('total_closing_stock_bdt')*2).write_parquet(workbook.with_suffix('.parquet'))
    after=evo.ensure(history,None,tmp_path/'graphs','stock','bdt')
    assert before!=after
    assert total(json.loads(gzip.decompress(after.read_bytes())),1)==2000
    assert workbook.stat().st_mtime_ns==stat.st_mtime_ns
    assert total(json.loads(gzip.decompress(before.read_bytes())),1)==1000


def test_scope_movements_preserve_constant_stock_and_name_measure_growth():
    prep=prepared([stock(6,rsl='>10M'),stock(7,rsl='6M–10M'),stock(8,rsl='>10M')])
    graph=evo.build_lens(prep.scoped({'rsl':['6M–10M']}),evo.LENS_BY_ID['stock'],'bdt')
    assert sum(x['value'] for x in graph['links'] if x['source'].endswith(':scope_entry'))==1000
    assert sum(x['value'] for x in graph['links'] if x['target'].endswith(':scope_exit'))==1000
    assert not any(x['kind'] in ('added','sales_unavailable','sec_sales','rotated_adjusted') for x in graph['nodes'])
    facts=evo.selected_facts(prep,evo.LENS_BY_ID['stock'],'bdt',{'rsl':['6M–10M']},[{'node':'outcome:M1:scope_entry'}])
    assert facts['facts']['total']['m'][0][3][0]==1000
    # Forecast and valuation changes are named as measure changes, never physical receipts.
    measure=prepared([stock(6,exposure_bdt=100),stock(7,exposure_bdt=500)])
    graph=evo.build_lens(measure,evo.LENS_BY_ID['exposure'],'bdt')
    assert next(n['label'] for n in graph['nodes'] if n['kind']=='added').startswith('Exposure increase')


def test_measure_labels_match_underlying_metric_across_all_lenses_and_drilldowns():
    rows=[
        stock(6,rsl='>10M',amount=500,exposure_bdt=100,lnd_fc_bdt=50),
        stock(7,rsl='6M–10M',amount=800,exposure_bdt=300,lnd_fc_bdt=150),
    ]
    prep=prepared(rows)
    expected={
        'exposure': 'Exposure',
        'lnd': 'L&D FC',
        'stock': 'Closing stock',
        'rsl': 'Closing stock',
        'cohort': 'Exposure',
    }
    for lens_id, measure in expected.items():
        lens=evo.LENS_BY_ID[lens_id]
        graph=evo.build_lens(prep,lens,'bdt')
        assert graph['metadata']['lens']['measure']==measure
        added=next(n for n in graph['nodes'] if n['kind']=='added')
        assert added['label']==f'{measure} increase after Jul'
        target='category:M2:rsl:6M–10M' if lens['rsl'] else 'category:M2:sales_push'
        drilled=evo.build_selection_path(prep,lens,'bdt',{},[{'node':target}])
        assert drilled['metadata']['lens']['measure']==measure
        assert drilled['metadata']['lens']['label'].startswith(f'{measure} — Selected ')
        assert drilled['selection']['measure']==measure
        drilled_added=next(n for n in drilled['nodes'] if n['kind']=='added')
        assert drilled_added['label']==f'{measure} increase after Jul'
    added_facts=evo.selected_facts(prep,evo.LENS_BY_ID['rsl'],'bdt',{},[{'node':'outcome:M1:added'}])
    assert added_facts['selection']['label']=='Closing stock increase'
    assert added_facts['selection']['measure']=='Closing stock'
    scope_prep=prepared([stock(6,rsl='>10M'),stock(7,rsl='6M–10M')])
    scope_facts=evo.selected_facts(scope_prep,evo.LENS_BY_ID['rsl'],'bdt',{'rsl':['6M–10M']},[{'node':'outcome:M1:scope_entry'}])
    assert scope_facts['selection']['label']=='Entered selected scope'


def test_snapshot_attributes_use_current_rsl_and_exposure():
    rows=[stock(6,rsl='>10M'),stock(7,rsl='3M–6M',exposure_bdt=100,exposure_kl=1)]
    graph=evo.build_lens(prepared(rows),evo.LENS_BY_ID['rsl'],'bdt')
    latest=next(n for n in graph['nodes'] if n['id']=='category:M2:rsl:3M–6M')
    assert latest['rsl_values']==[['3M–6M',1000]]
    assert latest['exposure_mix_values']==[['Exposure',100],['Non-exposure closing stock',900]]
    assert graph['lineages']['snapshots']['M1']['0']==[0,0.5]
    assert graph['lineages']['snapshots']['M2']['0']==[2,0.1]


def test_snapshot_mixes_preserve_split_physical_rows_and_category_context():
    prep=prepared([stock(rsl='>10M',amount=400,status='Good stock',exposure_bdt=0,exposure_kl=0,lnd_fc_bdt=0,lnd_fc_kl=0),
                   stock(rsl='3M–6M',amount=600,exposure_bdt=300)])
    rsl=evo.build_lens(prep,evo.LENS_BY_ID['rsl'],'bdt')
    high=next(n for n in rsl['nodes'] if n['id']=='category:M1:rsl:>10M')
    assert high['rsl_values']==[['>10M',400]]
    assert high['exposure_mix_values']==[['Non-exposure closing stock',400]]
    stock_graph=evo.build_lens(prep,evo.LENS_BY_ID['stock'],'bdt')
    good=next(n for n in stock_graph['nodes'] if n['id']=='category:M1:good_stock')
    assert good['rsl_values']==[['>10M',400]]
    hub=next(n for n in stock_graph['nodes'] if n['id']=='month:M1')
    assert dict(hub['rsl_values'])=={'>10M':400,'3M–6M':600}
    mixes=stock_graph['lineages']['snapshots']['M1']['0'][2]
    assert mixes['good_stock']==[[0,1.0,0.0]]
    assert sum(row[1] for row in mixes['*'])==1


def test_physical_identity_price_changes_duplicates_and_material_boundaries():
    prep=prepared([stock(6),stock(7,batch='dhaka1001BA0626-220.000-170.000')])
    for unit,expected in [('bdt',1000),('kl',10000)]:
        graph=evo.build_lens(prep,evo.LENS_BY_ID['stock'],unit)
        assert total(graph,2)==expected
        assert not any(n['kind']=='added' for n in graph['nodes'])
    # Source rows sharing a physical identity aggregate before flow allocation.
    duplicates=prepared([stock(6,amount=400),stock(6,amount=600),stock(7)])
    assert total(evo.build_lens(duplicates,evo.LENS_BY_ID['stock'],'bdt'),1)==1000
    distinct=prepared([stock(6,material='1001'),stock(7,material='1002')])
    graph=evo.build_lens(distinct,evo.LENS_BY_ID['stock'],'bdt')
    assert any(n['kind']=='added' for n in graph['nodes'])
    assert distinct.batches.height==2
    # Only validated numeric price segments are removed; hyphenated batch codes survive.
    assert prepared([stock(batch='town-material-physical-batch')]).batches['batch'][0]=='town-material-physical-batch'


def test_snapshot_context_carry_exit_added_hub_and_hidden10():
    prep=prepared([stock(6,rsl='>10M'),stock(7,rsl='6M–10M',amount=800)])
    lens=evo.LENS_BY_ID['rsl']
    carry=evo.selected_facts(prep,lens,'bdt',{},[{'source':'category:M1:rsl:>10M','target':'month:M2'}])
    assert carry['snapshot']=='2026-07-28'
    assert carry['group']=='6M–10M'
    assert carry['facts']['total']['m'][1][2][0]==800
    hidden=evo.selected_facts(prep,lens,'bdt',{},[{'source':'category:M1:rsl:>10M','target':'month:M2','hide10':True}])
    assert hidden['snapshot']==carry['snapshot']
    assert hidden['group']==carry['group']
    exit=evo.selected_facts(prep,lens,'bdt',{},[{'source':'category:M1:rsl:>10M','target':'outcome:M1:sales_unavailable'}])
    assert exit['snapshot']=='2026-06-28'
    assert exit['group']=='>10M'
    assert math.isclose(exit['facts']['total']['m'][0][3][0],200)
    hub=evo.selected_facts(prep,lens,'bdt',{},[{'node':'month:M2'}])
    assert hub['facts']['total']['m'][1][2][0]==800
    growth=prepared([stock(6,amount=800),stock(7,amount=1000)])
    added=evo.selected_facts(growth,lens,'bdt',{},[{'node':'outcome:M1:added'}])
    assert added['snapshot']=='2026-07-28'
    assert added['facts']['total']['m'][1][2][0]==200


def test_selected_facts_api_validates_and_serves_exact_facts(tmp_path):
    from server.app import make_server
    from server.runs import Store

    history=tmp_path/'history'
    history.mkdir()
    pl.DataFrame([stock(),stock(batch='good',status='Good stock')]).write_excel(history/'saved.xlsx')
    store=Store(tmp_path/'runs',history,start_worker=False)
    server=make_server(store,port=0)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        connection=http.client.HTTPConnection('127.0.0.1',server.server_address[1])
        query=urlencode({'unit':'bdt','path':json.dumps([{'node':'category:M1:sales_push'}])})
        connection.request('GET','/api/evolution/stock/facts?'+query)
        response=connection.getresponse()
        body=json.loads(response.read())
        assert response.status==200,body
        assert {r['category'] for r in body['rows']}=={'Actionable'}
        connection.request('GET','/api/evolution/stock/facts?unit=bdt&path=[]')
        response=connection.getresponse()
        response.read()
        assert response.status==400
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        store.close()


def test_unfiltered_exposure_and_lnd_do_not_emit_scope_nodes_for_good_stock_transitions():
    rows=[
        stock(6,batch='b1',status='Actionable',rsl='>10M',exposure_bdt=500,lnd_fc_bdt=250),
        stock(7,batch='b1',status='Good stock',rsl='>10M',exposure_bdt=500,lnd_fc_bdt=250),
        stock(8,batch='b1',status='Actionable',rsl='>10M',exposure_bdt=500,lnd_fc_bdt=250),
    ]
    prep=prepared(rows)
    for lens_id, expected in [('exposure', 0), ('lnd', 0), ('cohort', 500)]:
        graph=evo.build_lens(prep,evo.LENS_BY_ID[lens_id],'bdt')
        assert not any(n['kind'] in ('scope_entry','scope_exit') for n in graph['nodes']),lens_id
        assert sum(x['value'] for x in graph['links'] if x['target'].endswith(':resolved'))==expected
        assert sum(x['value'] for x in graph['links'] if x['source'].endswith(':added'))==expected

    # Ordinary Good-label transfers retain totals; explicit RSL aging is a scope exit.
    mixed=prepared(rows+[
        stock(6,batch='b2',status='Actionable',rsl='>10M',exposure_bdt=300),
        stock(7,batch='b2',status='Actionable',rsl='6M–10M',exposure_bdt=300),
    ])
    graph=evo.build_lens(mixed.scoped({'rsl':['>10M']}),evo.LENS_BY_ID['exposure'],'bdt')
    assert sum(x['value'] for x in graph['links'] if x['target'].endswith(':scope_exit'))==300
    assert sum(x['value'] for x in graph['links'] if x['target'].endswith(':resolved'))==0
    assert not any(n['kind']=='scope_entry' for n in graph['nodes'])


def test_cohort_ignores_rsl_filter_in_cached_artifact_and_facts(tmp_path,monkeypatch):
    import gzip

    history=tmp_path/'history'
    history.mkdir()
    monkeypatch.setenv('FSNE_CACHE_DIR',str(tmp_path/'parsed'))
    pl.DataFrame([
        stock(6,batch='aged',rsl='>10M',exposure_bdt=400),
        stock(7,batch='aged',rsl='6M–10M',exposure_bdt=400),
        stock(6,batch='other',rsl='6M–10M',exposure_bdt=200),
        stock(7,batch='other',rsl='6M–10M',exposure_bdt=200),
    ]).write_excel(history/'saved.xlsx')
    with evo.cached_artifact(history,None,tmp_path/'graphs','cohort','bdt',{'rsl':['>10M']}) as path:
        payload=json.loads(gzip.decompress(path.read_bytes()))
    assert total(payload,1)==400
    assert total(payload,2)==400
    assert payload['filters']=={}
    assert not any(n['kind'] in ('scope_entry','scope_exit') for n in payload['nodes'])
    facts=evo.query_selected_facts(history,None,'cohort','bdt',{'rsl':['>10M']},[{'node':'month:M2'}])
    assert facts['snapshot']=='2026-07-28'
    assert sum(r['exposure_bdt'] for r in facts['rows'] if r['j']==1)==400
