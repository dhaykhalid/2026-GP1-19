"""Results."""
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


from restep.reports import export_index
index=export_index(ROOT)
display(index)
print('Figures:',ROOT/'.local/report/figures')
print('Tables:',ROOT/'.local/report/tables')
print('Index:',ROOT/'.local/report/index.csv')

# ReStep: export one real FoG-STAR step from each leg for the mirroring figure (Fig. md-mirroring, panel b).
# Uses the current project and the same causal 0.5-20 Hz filter as preprocessing.py.
# Output: .local/report/tables/mirroring_example.csv (about 120 rows) + correlations printed below.
import numpy as np, pandas as pd, json
from pathlib import Path
from scipy.signal import butter, sosfilt, sosfilt_zi

RAW = ROOT / 'data/raw/sensor_data.csv'           # FoG-STAR v3 sensor file
SUBJECT = 2                                                     # a development participant (not in the test set)
FS, WIN = 60, 120
AX = ['x', 'y', 'z']
CH = [f'ankle{s}_{g}_{a}' for s in 'LR' for g in ('acc', 'gyro') for a in AX]
M = {'acc': np.array([1, 1, -1]), 'gyro': np.array([-1, -1, 1])}  # protocol reflection

df = pd.read_csv(RAW)
d = df[(df.subjectID == SUBJECT) & (df.fog == 0) & (df.activity == 1)].dropna(subset=CH)
# contiguous walking stretches (same task, consecutive rows)
run = (d.index.to_series().diff() != 1).cumsum()
sos = butter(4, [0.5, 20.0], btype='bandpass', fs=FS, output='sos')
best = None
for _, g in d.groupby(run):
    if len(g) < 4 * FS: continue
    x = g[CH].to_numpy(float)
    zi = sosfilt_zi(sos)[:, :, None] * x[0][None, None, :]
    xf, _ = sosfilt(sos, x, axis=0, zi=zi)
    xf = xf[FS:]                                                 # drop the first second (filter start-up)
    gz = xf[:, CH.index('ankleL_gyro_z')]
    for a in range(0, len(xf) - 3 * FS, 15):
        score = gz[a:a + WIN].var()
        if best is None or score > best[0]:
            best = (score, xf[a:a + 3 * FS])
seg = best[1]
L = seg[:, :6]; R = seg[:, 6:]
# align the right leg's step to the left leg's step using the medio-lateral gyro (unchanged by mirroring)
lz, rz = L[:WIN, 5], R[:, 5]
lags = range(0, 61)
lag = max(lags, key=lambda k: np.corrcoef(lz, rz[k:k + WIN])[0, 1])
Lw, Rw = L[:WIN], R[lag:lag + WIN]
Lw = Lw - Lw.mean(0); Rw = Rw - Rw.mean(0)                       # per-window mean-centring, as in preprocessing
Lm = Lw * np.r_[M['acc'], M['gyro']]
names = [f'{g}_{a}' for g in ('acc', 'gyro') for a in AX]
print(f'participant {SUBJECT}; right leg shifted by {lag} samples ({lag / FS:.2f} s) to align the steps')
print(f'{"axis":8s} r(left, right)  r(mirrored left, right)')
for i, n in enumerate(names):
    print(f'{n:8s} {np.corrcoef(Lw[:, i], Rw[:, i])[0, 1]:+.2f}            {np.corrcoef(Lm[:, i], Rw[:, i])[0, 1]:+.2f}')
out = pd.DataFrame(np.c_[np.arange(WIN) / FS, Lw, Rw],
                   columns=['time_s'] + [f'L_{n}' for n in names] + [f'R_{n}' for n in names])
dest = ROOT / '.local/report/tables/mirroring_example.csv'
out.round(4).to_csv(dest, index=False)
json.dump({'subject': SUBJECT, 'lag_samples': int(lag)}, open(dest.with_suffix('.json'), 'w'))
print('saved', dest)
