"""Training."""
from pathlib import Path
import argparse
import os
import sys
import json

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1],
                    help='Project or separate experiment workspace')
parser.add_argument('--models', nargs='+', choices=['borzi_cnn','oday_cnn','tinierhar','tca','causal_tcn','restep_cnn'])
parser.add_argument('--configurations', nargs='+', choices=['C1','C2','C3','C4','C5','C6'])
parser.add_argument('--modalities', nargs='+', choices=['ACC','GYRO','ACC+GYRO'])
parser.add_argument('--folds', nargs='+', type=int, choices=range(1,6))
parser.add_argument('--diagnostic', action='store_true', help='One epoch for exactly one setting/fold; separate diagnostic directory')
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


import torch
if not args.diagnostic and not torch.cuda.is_available():raise RuntimeError('A CUDA GPU is required for the full training grid.')
from restep.core import MODELS,CONFIGS,MODALITIES
from restep.models import fetch_sources
from restep.training import train_grid, train_one
if (ROOT/"config/finalists.json").exists():
    raise RuntimeError("Use a fresh workspace without the historical finalist lock to train.")
RUN_MODELS=args.models or MODELS
RUN_CONFIGURATIONS=args.configurations or CONFIGS
RUN_MODALITIES=args.modalities or MODALITIES
RUN_FOLDS=args.folds or [1,2,3,4,5]
print('Requested fold runs:',len(RUN_MODELS)*len(RUN_CONFIGURATIONS)*len(RUN_MODALITIES)*len(RUN_FOLDS))
upstream={'borzi_cnn':'borzi','oday_cnn':'oday','tinierhar':'tiny','tca':'whar'}
if args.diagnostic:
    if len(RUN_MODELS)*len(RUN_CONFIGURATIONS)*len(RUN_MODALITIES)*len(RUN_FOLDS)!=1:
        parser.error('--diagnostic requires exactly one model, configuration, modality and fold')
    fetch_sources(ROOT,keys={upstream[n] for n in RUN_MODELS if n in upstream})
    summary=pd.DataFrame([train_one(ROOT,RUN_MODELS[0],RUN_CONFIGURATIONS[0],RUN_MODALITIES[0],RUN_FOLDS[0],epoch_limit=1,diagnostic=True)])
else:
    fetch_sources(ROOT,keys={upstream[n] for n in RUN_MODELS if n in upstream})
    summary=train_grid(ROOT,RUN_MODELS,RUN_CONFIGURATIONS,RUN_MODALITIES,RUN_FOLDS)
display(summary[['model','configuration','modality','fold','best_epoch','best_validation_loss']])

from restep.reports import training_report
if not args.diagnostic:
    training_report(ROOT)
    show_figure('F08_learning_curves')
