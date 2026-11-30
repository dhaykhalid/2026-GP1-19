"""Development ranking."""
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



from restep.evaluation import build_development
from restep.reports import development_report
single=build_development(ROOT,replay=args.replay)
if args.replay:
    cols=['auprc','auroc','auprc_L','auprc_R']
    reference=pd.read_csv(ROOT/'results/development/singles.csv').set_index('system_id')
    actual=single.set_index('system_id').loc[reference.index]
    np.testing.assert_allclose(actual[cols],reference[cols],atol=1e-10,rtol=0)
    print('PASS: 108 single-model development settings')
display(single.head(20))
development_report(ROOT)
show_figure('F09_development_heatmaps')
show_figure('F09b_development_ankles')
