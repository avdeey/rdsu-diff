"""Дополнительные расчёты к рецензии; Git и сторонние библиотеки не требуются."""
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median, mean, variance, quantiles
import csv
import json
from analyze_main import wilcoxon, signed_test, holm

ROOT = Path(__file__).resolve().parents[1] / "analysis"
ALGS = ('myers', 'patience', 'histogram')

def read(name):
    with (ROOT / name).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, delimiter=';'))

manifest = read('dataset_manifest.csv')
wide = read('results.csv')
long = read('extended_metrics.csv')
selection = json.loads((ROOT / 'selection.json').read_text(encoding='utf-8'))
assert len(manifest) == len(wide) == 150 and len(long) == 450
by_id = {r['candidate_id']: r for r in manifest}
by_wide = {r['candidate_id']: r for r in wide}
by_long = {(r['candidate_id'],r['algorithm']):r for r in long}
assert len(by_id) == len(by_wide) == 150 and len(by_long) == 450
assert set(by_long) == {(cid, a) for cid in by_id for a in ALGS}
assert set(by_id) == set(by_wide)
assert set(selection['selected_blocks']) == {r['block_id'] for r in manifest}
for cid, member in by_id.items():
    w = by_wide[cid]
    for field in ('block_id','group_raw','group_normalized','edit_scale'):
        assert w[field] == member[field]
    for a in ALGS:
        r = by_long[cid,a]
        for field in ('block_id','group_raw','group_normalized'):
            assert r[field] == member[field]
        assert r['apply_ok'] == r['repeat_ok'] == '1'
        assert int(r['L']) == sum(int(r[k]) for k in ('added','deleted','context','service'))
        assert int(r['E']) == int(r['added']) + int(r['deleted'])
        for metric in ('L','E','h'):
            assert int(r[metric]) == int(w[f'{metric}_{a}'])
            if a != 'myers':
                assert int(w[f'delta_{metric}_{a}']) == int(w[f'{metric}_myers']) - int(r[metric])
print('Согласованность CSV: 150 пар, 450 записей, все флаги apply_ok/repeat_ok равны 1.')
print('Флаги подтверждают содержание сохранённых данных, а не новый запуск Git.')
blocks = defaultdict(dict)
for r in wide:
    assert r['group_raw'] not in blocks[r['block_id']]
    blocks[r['block_id']][r['group_raw']] = r
assert len(blocks) == 75 and all(set(b) == {'R','U'} for b in blocks.values())

print('\nТаблица 1: медианы, Q1, Q3, разность медиан, SMD')
for attr in ('old_bytes','edit_scale','edit_regions'):
    r,u = ([int(x[attr]) for x in manifest if x['group_raw']==g] for g in ('R','U'))
    def info(values):
        qs = quantiles(values, n=4, method='inclusive')
        return [median(values),qs[0],qs[2]]
    smd = (mean(r)-mean(u)) / ((variance(r)+variance(u))/2)**0.5
    print(attr, info(r), info(u), median(r)-median(u), round(smd,3))

def delta(r,a):
    return int(r[f'delta_L_{a}'])
print('\nТаблица 3: группа, алгоритм, сумма L, медианы L/h/E')
for g in ('R','U'):
    rows = [r for r in wide if r['group_raw']==g]
    for a in ALGS:
        print(g, a, sum(int(r[f'L_{a}']) for r in rows),
              *(median(int(r[f'{k}_{a}']) for r in rows) for k in ('L','h','E')))

print('\nТаблица 5: внутри групп (W и точное p)')
records=[]
for g in ('R','U'):
    for a in ALGS[1:]:
        v = [delta(r,a) for r in wide if r['group_raw']==g]
        w,p = wilcoxon(v)
        records.append(dict(group=g, alg=a, pos=sum(x>0 for x in v), zero=v.count(0),
                            neg=sum(x<0 for x in v), W=w,p=p,p_holm=None))
holm(records,4)
for row in records: print(row)

def compare(selected):
    records=[]
    for a in ALGS[1:]:
        v=[delta(b['R'],a)-delta(b['U'],a) for b in selected]
        weights=[abs(x) for x in v if x]
        p=signed_test(weights, sum(x for x in v if x>0)) if weights else 1.0
        records.append(dict(algorithm=a,n=len(v),pos=sum(x>0 for x in v),zero=v.count(0),
            neg=sum(x<0 for x in v),median=median(v),mean=mean(v),p=p,p_holm=None))
    holm(records,2)
    for row in records: print(row)
print('\nТаблица 6: R–U, двусторонняя точная смена знаков разностей внутри блоков')
compare(list(blocks.values()))
preserved=[b for b in blocks.values() if all(b[g]['group_normalized']==g for g in ('R','U'))]
print('\nАнализ нормализации, сохранившиеся блоки:')
compare(preserved)
print('\nТаблица 7: общий объём, разница, процент, средняя разница')
base=sum(int(r['L_myers']) for r in wide)
for a in ALGS:
    total=sum(int(r[f'L_{a}']) for r in wide)
    print(a,total,total-base,100*(total-base)/base,(total-base)/len(wide))
print('\nТаблица 8: пригодность бинарного правила S>0')
for a in ALGS[1:]:
    tp,fp,fn,tn=(sum(r['group_raw']==g and (delta(r,a)>0)==positive for r in wide)
                  for g,positive in (('R',True),('R',False),('U',True),('U',False)))
    ppv=tp/(tp+fp); sens=tp/(tp+fn); spec=tn/(tn+fp)
    diff=-sum(delta(r,a) for r in wide if r['group_raw']=='R')
    print(a, dict(TP=tp,FP=fp,FN=fn,TN=tn,PPV=ppv,sensitivity=sens,
        specificity=spec,balanced_accuracy=(sens+spec)/2,volume_increase=diff))
