"""Configurations."""
from pathlib import Path
import argparse
import os
import sys
import json

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1],
                    help='Project or separate experiment workspace')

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


from restep.reports import configuration_report
weights=configuration_report(ROOT)
display(weights)
print('Computed FoG weight range:',weights.w_fog.min(),weights.w_fog.max())
show_figure('F06_configurations')

from restep.core import load_data,splits,fold_indices,configuration,sample_weights,class_counts
import numpy as np
X,y,ch,meta=load_data(ROOT);s=splits(ROOT);idx=fold_indices(meta,s,1,'train')
xx,yy=configuration(X,y,ch,idx,'C5','GYRO',1)
counts=class_counts(yy);w=sample_weights(yy,counts['w_fog'])
assert np.isclose(w.mean(),1)
assert np.isclose(w[yy==0].sum(),w[yy==1].sum(),rtol=1e-5)
print('Verified equal aggregate class loss weight on actual training examples. This does not equalize participant influence.')
