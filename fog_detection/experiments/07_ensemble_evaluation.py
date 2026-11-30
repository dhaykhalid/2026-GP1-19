"""Ensemble evaluation."""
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



from restep.evaluation import build_ensembles
from restep.reports import ensemble_report
ensembles=build_ensembles(ROOT,include_triples=True,replay=args.replay)
if args.replay:
    cols=['auprc','auroc','auprc_L','auprc_R']
    reference=pd.read_csv(ROOT/'results/development/ensembles.csv').set_index('system_id')
    actual=ensembles.set_index('system_id').loc[reference.index]
    np.testing.assert_allclose(actual[cols],reference[cols],atol=1e-9,rtol=0)
    print('PASS: 630 development ensembles')
print(ensembles.groupby('n_members').size())
display(ensembles.head(20))
ensemble_report(ROOT)
show_figure('F10_ensemble_gain')
