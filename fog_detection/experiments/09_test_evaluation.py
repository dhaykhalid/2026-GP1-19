"""Test evaluation."""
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



locked=json.loads((ROOT/'config/finalists.json').read_text())
if len(locked['systems'])!=8:raise RuntimeError('Expected eight frozen systems.')
print('Locked systems:',len(locked['systems']))
from restep.training import test_finalists
from restep.models import fetch_sources
from restep.reports import test_report
if args.replay:
    from restep.core import canonical_hash
    from restep.evaluation import metrics
    rows=[]; side_rows=[]
    for system in locked['systems']:
        sid=system['system_id']
        d=pd.read_csv(ROOT/'results/test'/f'{canonical_hash(sid)[:16]}_probabilities.csv')
        for rule,t in system['thresholds'].items():
            rows.append(dict(system_id=sid,strategy=rule,threshold=t,**metrics(d.true_label,d.probability,t)))
            for side,g in d.groupby('side'):
                side_rows.append(dict(system_id=sid,strategy=rule,threshold=t,side=side,**metrics(g.true_label,g.probability,t)))
    results=pd.DataFrame(rows)
    ref=pd.read_csv(ROOT/'results/test/overall.csv').set_index(['system_id','strategy'])
    actual=results.set_index(['system_id','strategy']).loc[ref.index]
    np.testing.assert_allclose(actual[ref.columns],ref,atol=1e-10,rtol=0,equal_nan=True)
    side_ref=pd.read_csv(ROOT/'results/test/per_side.csv').set_index(['system_id','strategy','side'])
    side_actual=pd.DataFrame(side_rows).set_index(['system_id','strategy','side']).loc[side_ref.index]
    np.testing.assert_allclose(side_actual[side_ref.columns],side_ref,atol=1e-10,rtol=0,equal_nan=True)
    print('PASS: 24 held-out test metric rows and 48 per-ankle rows')
else:
    fetch_sources(ROOT)
    results=test_finalists(ROOT,n_boot=load_protocol(ROOT)['bootstrap']['replicates'])
display(results[results.strategy=='eer'])
test_report(ROOT)
show_figure('F13_test_confusion_matrix')
show_figure('F14_test_ankle_comparison')
show_figure('F15_test_curves')
