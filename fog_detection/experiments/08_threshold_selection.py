"""Threshold selection."""
from pathlib import Path
import argparse
import os
import sys
import json

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1],
                    help='Project or separate experiment workspace')
parser.add_argument('--replay', action='store_true', help='Use frozen saved probabilities, not trained checkpoints')
args = parser.parse_args()
ROOT = args.root.expanduser().resolve()
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
os.environ.setdefault('MPLBACKEND', 'Agg')
from restep.core import setup, load_protocol
setup(ROOT)
import pandas as pd
import numpy as np


def display(value):
    if type(value).__name__ == "Styler":
        value = value.data
    print(value.to_string() if isinstance(value, (pd.DataFrame, pd.Series)) else value)


def Markdown(value):
    return value


def show_figure(name):
    print('Figure:', ROOT / '.local/report/figures' / f'{name}.png')

print('Project:', ROOT)

if not args.replay:
    from restep.core import canonical_hash
    lock_file=ROOT/'config/finalists.json'
    if lock_file.exists() and json.loads(lock_file.read_text())['protocol_hash'] != canonical_hash(load_protocol(ROOT)):
        raise RuntimeError('Historical lock: use --replay or a separate fresh workspace for new training.')



from restep.evaluation import lock_finalists
from restep.reports import threshold_report
if args.replay:
    from restep.evaluation import select_finalists, threshold, crossfit_thresholds
    lock=json.loads((ROOT/'config/finalists.json').read_text())
    final,primary=select_finalists(ROOT)
    assert primary==lock['primary_system_id']
    assert set(final.system_id)=={x['system_id'] for x in lock['systems']}
    rows=[]
    for system in lock['systems']:
        d=pd.read_csv(ROOT/system['prediction_file'])
        for rule,t in system['thresholds'].items():
            actual=threshold(d.true_label,d.probability,rule)
            np.testing.assert_allclose(actual,t,atol=1e-10,rtol=0)
            m,_=crossfit_thresholds(d,rule)
            rows.append(dict(system_id=system['system_id'],strategy=rule,final_development_threshold=actual,**m))
    table=pd.DataFrame(rows)
    ref=pd.read_csv(ROOT/'results/development/thresholds.csv').set_index(['system_id','strategy'])
    actual=table.set_index(['system_id','strategy']).loc[ref.index]
    cols=list(actual.columns)
    np.testing.assert_allclose(actual[cols],ref[cols],atol=1e-10,rtol=0,equal_nan=True)
    print('PASS: eight finalists, 24 thresholds and 24 cross-fitted development rows')
else:
    lock,table=lock_finalists(ROOT)
print('Primary system:',lock['primary_system_id'])
print('Selected systems:',len(lock['systems']))
assert len(lock['systems'])==8 and len(table)==24
display(pd.DataFrame([{'system_id':s['system_id'],'configuration':s['configuration'],'modality':s['modality'],'members':'+'.join(s['members'])} for s in lock['systems']]))
display(table)
print("Table metrics are cross-fitted. The following curves are descriptive results on all pooled development predictions.")
threshold_report(ROOT)
show_figure('F11_development_operating_points')
show_figure('F12_threshold_tradeoffs')
