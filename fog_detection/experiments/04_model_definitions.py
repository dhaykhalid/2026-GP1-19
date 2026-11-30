"""Model definitions."""
from pathlib import Path
import argparse
import os
import sys
import json

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1],
                    help='Project or separate experiment workspace')

parser.add_argument('--models', nargs='+', choices=['borzi_cnn','oday_cnn','tinierhar','tca','causal_tcn','restep_cnn'], help='Limit architecture setup/smoke tests')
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


from restep.models import fetch_sources
from restep.core import write_json
from restep.core import MODELS
selected=args.models or MODELS
upstream={'borzi_cnn':'borzi','oday_cnn':'oday','tinierhar':'tiny','tca':'whar'}
source_versions=fetch_sources(ROOT, keys={upstream[name] for name in selected if name in upstream})
write_json(ROOT/'.local/model_sources.json',source_versions)
display(pd.DataFrame(source_versions).T)

import numpy as np
if any(n not in ('borzi_cnn','oday_cnn') for n in selected): import torch
if any(n in ('borzi_cnn','oday_cnn') for n in selected): import tensorflow as tf
from restep.models import make_torch,make_keras
from restep.core import MODELS
from restep.reports import architecture_report,save_table
rows=[]
for name in selected:
    for channels in [3,6]:
        if name in ['borzi_cnn','oday_cnn']:
            tf.keras.backend.clear_session();model=make_keras(name,channels,ROOT)
            output=np.asarray(model(np.zeros((2,120,channels),np.float32),training=False))
            trainable=sum(int(np.prod(v.shape)) for v in model.trainable_weights)
        else:
            model=make_torch(name,channels,ROOT);model.eval()
            example=torch.zeros(2,1,120,channels) if name=='tinierhar' else torch.zeros(2,channels,120)
            with torch.inference_mode():output=model(example).numpy()
            trainable=sum(v.numel() for v in model.parameters() if v.requires_grad)
        assert output.shape[0]==2 and np.isfinite(output).all()
        rows.append({'model':name,'channels':channels,'trainable_parameters':trainable,'output_shape':str(output.shape)})
        del model
parameter_counts=pd.DataFrame(rows)
save_table(ROOT,parameter_counts,'T07b_parameter_counts','Counts from the actual instantiated implementations. Binary outputs and input channels are adapted to this study.')
display(parameter_counts)
display(architecture_report(ROOT))
show_figure('F07_reference_cnn')
