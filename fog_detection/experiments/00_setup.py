"""Setup."""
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


import platform,importlib.metadata
from restep.core import splits,write_json
p=load_protocol(ROOT);s=splits(ROOT)
display(pd.DataFrame([{'section':k,'value':str(v)} for k,v in p.items()]))
versions={'python':platform.python_version()}
for package in ['numpy','pandas','scipy','scikit-learn','torch','tensorflow','keras','pytorch-tcn']:
    try:versions[package]=importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:versions[package]='not installed in this runtime'
write_json(ROOT/'.local/runtime_versions.json',versions)
print('Development participants:',s['development_subjects'])
print('Fixed test participants:',s['test_subjects'])
print('The original study archive is separate. Local setup does not import old checkpoints.')

from restep.reports import protocol_report
protocol_report(ROOT)
show_figure('F01_pipeline')
