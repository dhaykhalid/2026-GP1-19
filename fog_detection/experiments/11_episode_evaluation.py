"""Episode evaluation."""
from pathlib import Path
import argparse
import os
import sys
import json

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1],
                    help='Project or separate experiment workspace')
parser.add_argument('--benchmark', action='store_true', help='Run a new local CPU benchmark instead of using the historical table')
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


import hashlib
import numpy as np
import pandas as pd


TEST_DIR=ROOT/'results/test'
DEV_DIR=ROOT/'results/development'
OUT=ROOT/'.local/episode_evaluation'
print('Project:',ROOT)
print('Test probability files:',len(list(TEST_DIR.glob('*_probabilities.csv'))))

lock_path=ROOT/'config/finalists.json'
used=TEST_DIR/'lock_used.json'
if used.exists():
    assert json.loads(used.read_text())==json.loads(lock_path.read_text()), 'Test predictions use a different lock' 
assert lock_path.exists(), f'Missing {lock_path}'
lock=json.loads(lock_path.read_text())
systems=lock['systems']
assert len(systems)==8, f'Expected eight systems; got {len(systems)}'
assert lock['primary_threshold']=='eer'

def system_slug(s):
    import re
    return re.sub(r'[^a-zA-Z0-9]+','_',s).strip('_')

inventory=[]
for s in systems:
    sid=s['system_id']; th=s['thresholds']['eer']
    matches=list(TEST_DIR.glob('*_probabilities.csv'))
    inventory.append(dict(system=sid, threshold=th, members='+'.join(s['members']),
                          n_test_probability_files=len(matches)))
display(pd.DataFrame(inventory))
assert list(TEST_DIR.glob('*_probabilities.csv')), 'No saved test probabilities found'

required=['segment_id','subjectID','sessionID','taskID','start_time','end_time','start_row','end_row','side','probability']
meta=pd.read_csv(ROOT/'data/processed/test/window_metadata.csv')
episodes=pd.read_csv(ROOT/'data/processed/test/fog_episodes.csv')
print('Metadata windows:',len(meta),'Clinical episodes:',len(episodes))
print('Episode columns:',list(episodes))
assert {'episode_id','subjectID','sessionID','taskID','onset_time','duration_s','start_row','end_row'}.issubset(episodes), 'Missing annotated episode fields'
episodes['offset_time']=episodes.onset_time+episodes.duration_s
assert (episodes.duration_s>0).all()
assert not episodes.duplicated(['episode_id']).any()
# Build a canonical key independent of probability-file row order.
KEY=['segment_id','subjectID','sessionID','taskID','start_row','end_row','start_time','end_time']
assert not meta.duplicated(KEY).any()
print('Test subjects:',sorted(meta.subjectID.unique()))

# First examine the available folder contents/metadata. This cell is intentionally read-only.
print('Test results files:')
for p in sorted(TEST_DIR.iterdir()): print('  ',p.name)
print('Lock system IDs:')
for s in systems: print(' ',s['system_id'],'development source:',s.get('prediction_file'))

# Match hashed probability files to the eight frozen system IDs by reproducing the
# exact saved confusion-matrix counts from results/test/overall.csv at each locked EER.
# This is a robust read-only fingerprint cross-check, NOT a test-label threshold search.
report=pd.read_csv(TEST_DIR/'overall.csv')
report=report[report.strategy.eq('eer')].set_index('system_id')
assert len(report)==8 and set(report.index)=={s['system_id'] for s in systems}
files=sorted(TEST_DIR.glob('*_probabilities.csv'))
assert len(files)==8, f'Expected 8 test prediction exports, found {len(files)}'
cache={}
for p in files:
    d=pd.read_csv(p)
    assert {'true_label','probability'}.issubset(d.columns)
    cache[p.name]=d
SYSTEM_FILE_MAP={}
for s in systems:
    sid=s['system_id'];ref=report.loc[sid];threshold=float(s['thresholds']['eer'])
    matches=[]
    for fname,d in cache.items():
        y=d.true_label.to_numpy(dtype=int)
        pred=(d.probability.to_numpy(dtype=float)>=threshold).astype(int)
        counts=(int(((y==1)&(pred==1)).sum()),int(((y==0)&(pred==1)).sum()),
                int(((y==0)&(pred==0)).sum()),int(((y==1)&(pred==0)).sum()))
        if counts==tuple(int(ref[k]) for k in ('tp','fp','tn','fn')):
            matches.append(fname)
    assert len(matches)==1, f'{sid}: expected one exactly matching probability file; found {matches}'
    SYSTEM_FILE_MAP[sid]=matches[0]
assert len(set(SYSTEM_FILE_MAP.values()))==8, 'Duplicate assigned prediction files'
print('Verified all eight fingerprints against saved EER confusion matrices:')
for sid,fname in SYSTEM_FILE_MAP.items():print(sid,'=>',fname)

def load_test_predictions(system):
    sid=system['system_id']
    if sid not in SYSTEM_FILE_MAP:
        raise ValueError(f'UNVERIFIED mapping for {sid}. Populate SYSTEM_FILE_MAP using 09_test_evaluation.py; cannot assume filename order.')
    p=TEST_DIR/SYSTEM_FILE_MAP[sid]
    assert p.is_file(),p
    df=pd.read_csv(p)
    assert set(required).issubset(df.columns),(sid,sorted(set(required)-set(df.columns)))
    assert df.probability.between(0,1).all(),sid
    assert df.side.isin(['L','R']).all(),sid
    assert not df.duplicated(KEY+['side']).any(),sid
    # compare all available key combinations to stored metadata
    chk=df[KEY].drop_duplicates().merge(meta[KEY],on=KEY,how='left',indicator=True)
    assert (chk._merge=='both').all(), f'{sid}: prediction rows have unknown metadata keys'
    return df.sort_values(['side','subjectID','sessionID','taskID','segment_id','start_row']).reset_index(drop=True)

def alarms_from_windows(df, threshold, consecutive=1):
    assert consecutive in (1,2)
    d=df.sort_values(['side','subjectID','sessionID','taskID','segment_id','start_row'])
    out=[];groups=['side','subjectID','sessionID','taskID','segment_id']
    for key,g in d.groupby(groups,sort=False):
        counter=0;active=False;last_start=None
        for r in g.itertuples(index=False):
            contiguous=last_start is not None and int(r.start_row)-int(last_start)==30
            if not contiguous: counter=0;active=False
            if float(r.probability)<threshold: counter=0;active=False
            else:
                counter+=1
                if counter>=consecutive and not active:
                    out.append(dict(side=key[0],subjectID=key[1],sessionID=key[2],taskID=key[3],segment_id=key[4],
                                    alarm_time=float(r.end_time)+1/60,alarm_end_row=int(r.end_row)))
                    active=True
            last_start=r.start_row
    return pd.DataFrame(out,columns=['side','subjectID','sessionID','taskID','segment_id','alarm_time','alarm_end_row'])

def merged_intervals(df):
    # Half-open [start_row, end_row+1) avoids floating-point drift and counts
    # overlapping windows only once. Segment IDs are processed independently.
    iv=sorted((int(r.start_row),int(r.end_row)+1) for r in df.itertuples(index=False))
    merged=[]
    for lo,hi in iv:
        if not merged or lo>merged[-1][1]: merged.append([lo,hi])
        else: merged[-1][1]=max(hi,merged[-1][1])
    return merged

def episode_coverage(df, eps, side):
    d=df[df.side==side]
    groups={key:merged_intervals(g) for key,g in d.groupby(['subjectID','sessionID','taskID'],sort=False)}
    rows=[]
    for er in eps.itertuples(index=False):
        bounds=groups.get((er.subjectID,er.sessionID,er.taskID),[])
        # Episode rows are inclusive; a fully covered episode has no absent samples.
        fully=any(lo<=int(er.start_row) and hi>=int(er.end_row)+1 for lo,hi in bounds)
        partly=any(lo<int(er.end_row)+1 and hi>int(er.start_row) for lo,hi in bounds)
        rows.append(dict(episode_id=er.episode_id,side=side,fully_covered=fully,partly_covered=partly,
                         coverage_status='full' if fully else ('partial' if partly else 'none')))
    audit=pd.DataFrame(rows)
    e=eps.merge(audit[['episode_id','coverage_status','fully_covered']],on='episode_id',validate='one_to_one')
    return e[e.fully_covered].copy(),e[~e.fully_covered].copy(),audit

def match_alarms(alarms, eligible_eps, all_eps, side):
    a=alarms[alarms.side==side].sort_values(['subjectID','sessionID','taskID','alarm_time']).copy()
    e=eligible_eps.copy(); all_e=all_eps.copy()
    matched=set();hits=[];false=[];repeat=[];ignored=[]
    for ar in a.itertuples(index=False):
        same=(e.subjectID.eq(ar.subjectID)&e.sessionID.eq(ar.sessionID)&e.taskID.eq(ar.taskID))
        within=same&e.onset_time.le(ar.alarm_time+1e-8)&e.offset_time.ge(ar.alarm_time-1e-8)
        candidates=e.loc[within&~e.episode_id.isin(matched)].sort_values(['onset_time','episode_id'])
        event=dict(side=side,subjectID=ar.subjectID,sessionID=ar.sessionID,
                   taskID=ar.taskID,segment_id=ar.segment_id,alarm_time=ar.alarm_time)
        if not candidates.empty:
            er=candidates.iloc[0];matched.add(er.episode_id)
            hits.append(dict(**event,episode_id=er.episode_id,onset_time=er.onset_time,
                             offset_time=er.offset_time,delay_s=ar.alarm_time-er.onset_time))
        elif within.any():repeat.append(event)
        else:
            # Out-of-scope episode alarms must not be branded false alarms.
            mask=(all_e.subjectID.eq(ar.subjectID)&all_e.sessionID.eq(ar.sessionID)&all_e.taskID.eq(ar.taskID)&
                  all_e.onset_time.le(ar.alarm_time+1e-8)&all_e.offset_time.ge(ar.alarm_time-1e-8))
            if mask.any():ignored.append(event)
            else:false.append(event)
    hits=pd.DataFrame(hits)
    missed=e[~e.episode_id.isin(matched)].copy()
    def events(v):return pd.DataFrame(v,columns=['side','subjectID','sessionID','taskID','segment_id','alarm_time'])
    return hits,missed,events(false),events(repeat),events(ignored)

def exposure_hours(df,side):
    d=df[df.side==side];samples=0
    # Segments cannot be implicitly connected across task or missing-data boundaries.
    for _,g in d.groupby(['subjectID','sessionID','taskID','segment_id']):
        samples+=sum(hi-lo for lo,hi in merged_intervals(g))
    return samples/60/3600

def evaluate_system(d,sys,n,all_episodes,split):
    alarms=alarms_from_windows(d,float(sys['thresholds']['eer']),n)
    rows=[];details=[];coverage_audits=[]
    for side in ('L','R'):
        eps,incomplete,coverage=episode_coverage(d,all_episodes,side)
        coverage['system']=sys['system_id'];coverage['split']=split;coverage['N']=n
        coverage_audits.append(coverage)
        hits,missed,false,repeated,ignored=match_alarms(alarms,eps,all_episodes,side)
        hours=exposure_hours(d,side);assert hours>0
        delay=hits.delay_s.to_numpy(float) if not hits.empty else np.array([])
        assert len(eps)==len(hits)+len(missed)
        rows.append(dict(split=split,system=sys['system_id'],N=n,side=side,
            annotated_episodes=len(eps),excluded_partial_episodes=int((incomplete.coverage_status=='partial').sum()),
            excluded_no_coverage_episodes=int((incomplete.coverage_status=='none').sum()),
            detected=len(hits),episode_sensitivity=len(hits)/len(eps) if len(eps) else np.nan,
            missed=len(missed),false_alarms=len(false),repeat_alarms_in_true_episodes=len(repeated),
            ignored_alarms_in_unevaluable_episodes=len(ignored),hours=hours,
            false_alarms_per_hour=len(false)/hours,
            delay_mean_s=np.mean(delay) if len(delay) else np.nan,
            delay_sd_s=np.std(delay,ddof=1) if len(delay)>1 else np.nan,
            delay_median_s=np.median(delay) if len(delay) else np.nan,
            delay_q25_s=np.percentile(delay,25) if len(delay) else np.nan,
            delay_q75_s=np.percentile(delay,75) if len(delay) else np.nan))
        for typ,v in [('hit',hits),('miss',missed),('false',false),('repeat',repeated),
                      ('ignored',ignored),('incomplete',incomplete)]:
            z=v.copy();z['event_type']=typ;z['split']=split;z['system']=sys['system_id'];z['N']=n;z['side']=side
            details.append(z)
    return rows,details,coverage_audits

dev_eps_path=ROOT/'data/processed/dev/fog_episodes.csv'
assert dev_eps_path.exists(),dev_eps_path
DEV_EPISODES=pd.read_csv(dev_eps_path)
assert set(['episode_id','subjectID','sessionID','taskID','onset_time','duration_s','start_row','end_row']).issubset(DEV_EPISODES.columns)
DEV_EPISODES['offset_time']=DEV_EPISODES.onset_time+DEV_EPISODES.duration_s
assert not DEV_EPISODES.duplicated('episode_id').any()

def load_dev_predictions(system):
    members=system['members'];sid=system['system_id'];conf=system['configuration']
    modality=system['modality'].replace('+','_')
    if len(members)==1:
        p=DEV_DIR/'probabilities'/f'{conf}_{modality}_{members[0]}.csv'
        assert p.exists(),f'Missing development OOF file: {p}'
        d=pd.read_csv(p)
    else:
        # Prefer the exact frozen development ensemble export, never recompute or
        # substitute predictions without validation against the lock.
        p=ROOT/system['prediction_file']
        assert p.exists(),f'Missing locked development ensemble prediction file: {p}'
        d=pd.read_csv(p)
    assert set(required).issubset(d.columns),(sid,set(required)-set(d.columns))
    assert d.probability.notna().all() and d.probability.between(0,1).all(),sid
    assert d.side.isin(['L','R']).all() and not d.duplicated(KEY+['side']).any(),sid
    return d

DEV_ROWS=[];DEV_DETAILS=[];DEV_COVERAGE=[]
for s in systems:
    d=load_dev_predictions(s)
    for N in (1,2):
        rr,detail,cov=evaluate_system(d,s,N,DEV_EPISODES,'development')
        DEV_ROWS+=rr; DEV_DETAILS+=detail;DEV_COVERAGE+=cov
DEV_SIDE=pd.DataFrame(DEV_ROWS)
assert len(DEV_SIDE)==32
print('Development results: all eight systems, two rules, two independent ankles')
display(DEV_SIDE[['system','N','side','annotated_episodes','detected','missed',
                  'false_alarms_per_hour','delay_mean_s','excluded_partial_episodes']])
print('Primary N=1 and supplementary N=2 are fixed for the test run. No result-driven rule selection.')

assert len(DEV_SIDE)==32 and set(DEV_SIDE.N)=={1,2},'Development audit was not completed'
assert set(SYSTEM_FILE_MAP)=={s['system_id'] for s in systems},'Missing verified test probability mapping'
assert len(set(SYSTEM_FILE_MAP.values()))==8
all_rows=[];all_detail=[];TEST_COVERAGE=[]
for sys in systems:
    d=load_test_predictions(sys)
    for N in (1,2):
        rr,detail,cov=evaluate_system(d,sys,N,episodes,'test')
        all_rows+=rr;all_detail+=detail;TEST_COVERAGE+=cov
side_table=pd.DataFrame(all_rows)
assert len(side_table)==32
print('Held-out test side-specific results:')
display(side_table)

def summarize(side_data,detail_frames):
    summary=[]
    for (split,system,N),g in side_data.groupby(['split','system','N'],sort=False):
        hit_frames=[t for t in detail_frames if not t.empty and 'event_type' in t and
                    t['event_type'].iloc[0]=='hit' and t['system'].iloc[0]==system and t['N'].iloc[0]==N]
        delay=pd.concat(hit_frames,ignore_index=True).delay_s.to_numpy() if hit_frames else np.array([])
        actual=int(g.annotated_episodes.sum());det=int(g.detected.sum());miss=int(g.missed.sum())
        assert actual==det+miss
        fa=int(g.false_alarms.sum());hours=float(g.hours.sum());assert hours>0
        summary.append(dict(split=split,system=system,N=N,ankle_episode_opportunities=actual,
              detected=det,episode_sensitivity_pct=100*det/actual if actual else np.nan,missed=miss,
              false_alarms=fa,per_sensor_hours=hours,false_alarms_per_hour=fa/hours,
              excluded_partial=int(g.excluded_partial_episodes.sum()),
              excluded_no_coverage=int(g.excluded_no_coverage_episodes.sum()),
              delay_mean_s=np.mean(delay) if len(delay) else np.nan,
              delay_sd_s=np.std(delay,ddof=1) if len(delay)>1 else np.nan,
              delay_median_s=np.median(delay) if len(delay) else np.nan,
              delay_q25_s=np.percentile(delay,25) if len(delay) else np.nan,
              delay_q75_s=np.percentile(delay,75) if len(delay) else np.nan))
    return pd.DataFrame(summary)

dev_summary=summarize(DEV_SIDE,DEV_DETAILS)
summary=summarize(side_table,all_detail)
primary=summary[summary.N==1].copy()
print('Primary test results (N=1):')
display(primary)
OUT.mkdir(parents=True,exist_ok=True)
DEV_SIDE.to_csv(OUT/'development_episode_metrics_by_ankle.csv',index=False)
dev_summary.to_csv(OUT/'development_episode_metrics_N1_N2.csv',index=False)
side_table.to_csv(OUT/'test_episode_metrics_by_ankle.csv',index=False)
summary.to_csv(OUT/'test_episode_metrics_all_8_systems_N1_N2.csv',index=False)
primary.to_csv(OUT/'test_episode_metrics_primary_N1.csv',index=False)
for split,details in [('development',DEV_DETAILS),('test',all_detail)]:
    for typ in ('hit','miss','false','repeat','ignored','incomplete'):
        frames=[t for t in details if not t.empty and t.event_type.iloc[0]==typ]
        if frames:pd.concat(frames,ignore_index=True).to_csv(OUT/f'{split}_event_audit_{typ}.csv',index=False)
for split,audits in [('development',DEV_COVERAGE),('test',TEST_COVERAGE)]:
    pd.concat(audits,ignore_index=True).to_csv(OUT/f'{split}_episode_coverage_audit.csv',index=False)
config=dict(primary_alarm='N=1, one EER-positive window per positive run',
    secondary_alarm='N=2 consecutive EER-positive windows per run',
    thresholds='existing per-system development-locked EER, never refitted',
    timestamp='final decisive window end, inclusive sensor endpoint +1/60 s',
    matching='strict within annotated onset and offset; same subject/session/task; one-to-one; no padding',
    coverage='full sample-level coverage of original annotated interval by union of prediction input windows; incomplete episodes excluded and audited',
    repeats='inside already matched real episode counted separately, not false alarms',
    ignored='alarm during annotated but incompletely covered episode not counted as a false alarm',
    false_alarm_denominator='union of window-covered monitored time per ankle in hours; left/right are independent sensor-hours',
    test_history=lock.get('test_history'),protocol_hash=lock.get('protocol_hash'))
(OUT/'METHODS_AND_LIMITATIONS.json').write_text(json.dumps(config,indent=2))
print('Saved exports to:',OUT)

from restep.core import canonical_hash
historical = lock.get('protocol_hash') != canonical_hash(load_protocol(ROOT))
if not historical:
    for name, frame in [('development.csv',dev_summary),('test.csv',summary),
                        ('development_per_ankle.csv',DEV_SIDE),('test_per_ankle.csv',side_table)]:
        frame.to_csv(ROOT/'results/episode'/name,index=False)
    print('New training run: core episode results generated. Historical candidate-specific analyses and CPU timings are not reused.')
    raise SystemExit(0)

import matplotlib.pyplot as plt


assert 'primary' in globals() and len(primary) == 8, 'Run earlier cells first.'
assert set(primary.N) == {1}, 'This table must use the primary N=1 alarm rule.'
assert (primary.ankle_episode_opportunities == primary.detected + primary.missed).all()
assert np.allclose(primary.false_alarms/primary.per_sensor_hours, primary.false_alarms_per_hour)

DISPLAY_NAMES = {
    'C6|GYRO|restep_cnn': 'ReStep CNN',
    'C6|GYRO|tinierhar': 'TinierHAR',
    'C6|GYRO|tinierhar+restep_cnn': 'TinierHAR + ReStep',
    'C6|ACC+GYRO|oday_cnn': "O'Day CNN",
    'C1|GYRO|tinierhar': 'TinierHAR (C1)',
    'C6|ACC+GYRO|tca': 'TCA',
    'C4|GYRO|borzi_cnn': 'Borzì CNN',
    'C5|ACC+GYRO|causal_tcn': 'Causal TCN',
}
MAIN_IDS = [
    'C6|GYRO|restep_cnn',
    'C6|GYRO|tinierhar',
    'C6|GYRO|tinierhar+restep_cnn',
    'C6|ACC+GYRO|oday_cnn',
]
assert set(MAIN_IDS).issubset(set(primary.system))

def compact_table(df):
    return pd.DataFrame([
        {
            'System': DISPLAY_NAMES.get(r.system,r.system),
            'Detected episodes, n/N (%)': f'{r.detected}/{r.ankle_episode_opportunities} ({r.episode_sensitivity_pct:.1f}%)',
            'Missed, n': int(r.missed),
            'False detections, n (per h)': f'{r.false_alarms} ({r.false_alarms_per_hour:.1f}/h)',
            'Mean delay (s)': f'{r.delay_mean_s:.2f}',
        }
        for r in df.itertuples(index=False)
    ])

main = primary.set_index('system').loc[MAIN_IDS].reset_index()
main_table = compact_table(main)
appendix_table = compact_table(primary)

OUT.mkdir(parents=True, exist_ok=True)
main_table.to_csv(OUT/'CH5_FINAL_EPISODE_TABLE.csv',index=False)
appendix_table.to_csv(OUT/'APPENDIX_EPISODE_TABLE_8_SYSTEMS.csv',index=False)

display(Markdown('### Table — Episode-level test evaluation (primary N=1, EER)'))
display(main_table.style.hide(axis='index').set_properties(**{'text-align':'left'}))
display(Markdown('**Table note.** Each ankle is evaluated as an independent single-sensor configuration. N counts evaluable ankle-specific episode opportunities, not distinct freezes. False alarms/hour uses monitored sensor-hours; mean delay is calculated over detected episodes only.'))
display(Markdown('### Appendix — all eight systems (same definitions)'))
display(appendix_table.style.hide(axis='index'))
print('Saved report tables:', OUT/'CH5_FINAL_EPISODE_TABLE.csv', 'and', OUT/'APPENDIX_EPISODE_TABLE_8_SYSTEMS.csv')

# Uncluttered, report-friendly figures; the table is the primary result.
import matplotlib.ticker as mticker
labels = [DISPLAY_NAMES[s] for s in MAIN_IDS]
xs = np.arange(len(labels))

plt.rcParams.update({'font.size': 10, 'axes.spines.top': False, 'axes.spines.right': False,
                     'savefig.facecolor': 'white'})

def export_bar(values, ylabel, filename, *, percentage=False, annotations=None):
    fig, ax = plt.subplots(figsize=(8.6, 4.3))
    bars = ax.bar(xs, values, width=.62, color='#385E76')
    ax.set_xticks(xs, labels)
    ax.set_ylabel(ylabel)
    ax.yaxis.grid(True, alpha=.17, linewidth=.8)
    ax.set_axisbelow(True)
    upper = 100 if percentage else float(max(values))*1.22
    ax.set_ylim(0, upper)
    if percentage:
        ax.yaxis.set_major_locator(mticker.MultipleLocator(20))
    for b, v, txt in zip(bars, values, annotations or [f'{v:.1f}' for v in values]):
        ax.annotate(txt, (b.get_x()+b.get_width()/2, b.get_height()),
                    xytext=(0, 5), textcoords='offset points', ha='center', va='bottom', fontsize=9)
    fig.tight_layout(pad=1.4)
    fig.savefig(OUT/f'{filename}.png', dpi=300, bbox_inches='tight')
    fig.savefig(OUT/f'{filename}.pdf', bbox_inches='tight')
    plt.show()

export_bar(main.episode_sensitivity_pct.to_numpy(), 'Episode sensitivity (%)',
           'CH5_FIG_episode_sensitivity', percentage=True,
           annotations=[f'{r.detected}/{r.ankle_episode_opportunities} ({r.episode_sensitivity_pct:.1f}%)'
                        for r in main.itertuples(index=False)])
export_bar(main.false_alarms_per_hour.to_numpy(), 'False detection events / sensor-hour',
           'CH5_FIG_false_detections_per_hour',
           annotations=[f'{r.false_alarms_per_hour:.1f}/h' for r in main.itertuples(index=False)])
print('Figures exported to:', OUT)

# ReStep CNN ONLY: the examiner's suggested two-positive-window cue rule.
# All values are read directly from the locked, previously computed summaries.
import matplotlib.pyplot as plt


SID = 'C6|GYRO|restep_cnn'
assert {'summary', 'dev_summary', 'OUT'}.issubset(globals()), 'Run previous cells first.'
test_rule = summary.loc[summary.system.eq(SID)].set_index('N').sort_index()
dev_rule = dev_summary.loc[dev_summary.system.eq(SID)].set_index('N').sort_index()
assert set(test_rule.index) == {1,2} and set(dev_rule.index) == {1,2}
assert (test_rule.ankle_episode_opportunities == test_rule.detected + test_rule.missed).all()

rule_table = pd.DataFrame({
    'Cue confirmation': ['N=1: first positive window', 'N=2: two consecutive positives'],
    'Detected episodes, n/N (%)': [
        f"{int(r.detected)}/{int(r.ankle_episode_opportunities)} ({r.episode_sensitivity_pct:.1f}%)"
        for _, r in test_rule.iterrows()],
    'Missed episodes, n': test_rule.missed.astype(int).to_numpy(),
    'False detections, n': test_rule.false_alarms.astype(int).to_numpy(),
    'False detections / sensor-hour': test_rule.false_alarms_per_hour.round(1).to_numpy(),
    'Mean detection delay, s': test_rule.delay_mean_s.round(2).to_numpy(),
})
OUT.mkdir(parents=True, exist_ok=True)
rule_table.to_csv(OUT/'CH5_REVIEWER_FALSE_CUE_N1_VS_N2.csv', index=False)
display(Markdown('#### Table — Consecutive-window confirmation, ReStep CNN (test)'))
display(rule_table.style.hide(axis='index').format(precision=2))

rates = test_rule.false_alarms_per_hour.to_numpy(dtype=float)
counts = test_rule.false_alarms.to_numpy(dtype=int)
reduction = 100 * (counts[0] - counts[1]) / counts[0]
fig, ax = plt.subplots(figsize=(8.4, 3.8))
labels = ['N=1  ·  Immediate trigger', 'N=2  ·  Two-window confirmation']
bars = ax.barh(labels, rates, height=0.43, color='#385E76')
ax.invert_yaxis()
ax.set_xlim(0, max(rates) * 1.23)
ax.set_xlabel('False detection events per sensor-hour')
ax.set_title('False detections under two cue-confirmation rules', fontsize=12.5, weight='bold', pad=16)
ax.spines[['top', 'right', 'left']].set_visible(False)
ax.tick_params(axis='y', length=0)
ax.grid(axis='x', ls=':', alpha=.25)
ax.set_axisbelow(True)
for b, rate in zip(bars, rates):
    ax.text(rate+3, b.get_y()+b.get_height()/2, f'{rate:.1f}/h', va='center', fontsize=10, weight='bold')
fig.text(.5, .018, f'N=2: {reduction:.1f}% fewer false detection events ({counts[0]} to {counts[1]})',
         ha='center', fontsize=10)
fig.tight_layout(rect=(0,.07,1,1))
for ext in ('png','pdf'):
    fig.savefig(OUT/f'CH5_REVIEWER_FALSE_CUE_N1_VS_N2.{ext}', dpi=300, bbox_inches='tight', facecolor='white')
plt.show()

print('Development cross-check (not shown in figure):')
for N in (1,2):
    r = dev_rule.loc[N]
    print(f'N={N}: {int(r.detected)}/{int(r.ankle_episode_opportunities)} detected, '
          f'{int(r.false_alarms)} false detection events, {r.false_alarms_per_hour:.1f}/sensor-hour')
print('Saved review table and PNG/PDF figure to:', OUT)

# Sources are earlier pipeline outputs. Fail clearly if any are missing; never silently use another candidate.
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator


FINALISTS = [
    ('TinierHAR', 'C6|GYRO|tinierhar'),
    ('Ensemble', 'C6|GYRO|tinierhar+restep_cnn'),
    ('ReStep CNN', 'C6|GYRO|restep_cnn'),
]
ID_TO_NAME = dict((sid, name) for name,sid in FINALISTS)
COMPARE_OUT = OUT/'release2_comparison'
COMPARE_OUT.mkdir(parents=True, exist_ok=True)

singles_path = DEV_DIR/'singles.csv'
ensembles_path = ROOT/'results/development/ensembles.csv'
overall_path = TEST_DIR/'overall.csv'
for _p in (singles_path,ensembles_path,overall_path):
    assert _p.is_file(), f'Expected saved pipeline result: {_p}'
_dev_single = pd.read_csv(singles_path)
_dev_ensemble = pd.read_csv(ensembles_path)
_test_windows = pd.read_csv(overall_path)
_dev_ep = dev_summary.copy() # Generated in Section 6 above
_test_ep = summary.copy()    # Generated in Section 6 above
assert (_dev_ep.N.eq(2).sum() >= 3) and (_test_ep.N.eq(2).sum() >= 3)
assert not _test_windows.duplicated(['system_id','strategy']).any()

records=[]
for model, sid in FINALISTS:
    _d = (_dev_ensemble if '+' in sid else _dev_single)
    _d = _d.loc[_d.system_id.eq(sid)]
    _w = _test_windows.loc[_test_windows.system_id.eq(sid) & _test_windows.strategy.eq('eer')]
    _ed = _dev_ep.loc[_dev_ep.system.eq(sid) & _dev_ep.N.eq(2)]
    _et = _test_ep.loc[_test_ep.system.eq(sid) & _test_ep.N.eq(2)]
    assert len(_d)==len(_w)==len(_ed)==len(_et)==1, f'Non-unique/missing frozen result for {sid}'
    _d,_w,_ed,_et = _d.iloc[0],_w.iloc[0],_ed.iloc[0],_et.iloc[0]
    assert int(_ed.ankle_episode_opportunities)==120 and int(_et.ankle_episode_opportunities)==52
    records.append(dict(
        model=model,system_id=sid,modality='GYRO',configuration='C6',
        dev_auprc=float(_d.auprc),dev_auroc=float(_d.auroc),
        test_auprc=float(_w.auprc),test_auroc=float(_w.auroc),
        test_threshold_eer=float(_w.threshold),test_sensitivity=float(_w.sensitivity),
        test_specificity=float(_w.specificity),test_precision=float(_w.precision),
        test_f1=float(_w.f1),test_accuracy=float(_w.accuracy),
        dev_episodes_detected=int(_ed.detected),dev_episodes_total=int(_ed.ankle_episode_opportunities),
        dev_episode_sensitivity_pct=float(_ed.episode_sensitivity_pct),
        dev_false_events=int(_ed.false_alarms),dev_false_per_sensor_hour=float(_ed.false_alarms_per_hour),
        dev_delay_median_s=float(_ed.delay_median_s),dev_delay_mean_s=float(_ed.delay_mean_s),
        test_episodes_detected=int(_et.detected),test_episodes_total=int(_et.ankle_episode_opportunities),
        test_episode_sensitivity_pct=float(_et.episode_sensitivity_pct),
        test_false_events=int(_et.false_alarms),test_false_per_sensor_hour=float(_et.false_alarms_per_hour),
        test_delay_median_s=float(_et.delay_median_s),test_delay_mean_s=float(_et.delay_mean_s),
    ))
comparison = pd.DataFrame.from_records(records)
comparison.to_csv(COMPARE_OUT/'R2_FULL_DEVELOPMENT_TEST_COMPARISON.csv', index=False)
display(Markdown('### Full development + held-out test metrics (three candidates)'))
display(comparison.round(4).set_index('model').T)
print('Saved:', COMPARE_OUT/'R2_FULL_DEVELOPMENT_TEST_COMPARISON.csv')

# Human-readable report table, with development/test as separate columns.
rows=[]
metric_specs=[
 ('Detection','AUPRC','dev_auprc','test_auprc','{:.3f}'),
 ('Detection','AUROC','dev_auroc','test_auroc','{:.3f}'),
 ('Detection','Episode sensitivity, N=2 (%)','dev_episode_sensitivity_pct','test_episode_sensitivity_pct','{:.1f}'),
 ('Detection','Episodes detected, N=2','dev_episodes_detected','test_episodes_detected','{:.0f}'),
 ('Detection','False detections / sensor-hour, N=2','dev_false_per_sensor_hour','test_false_per_sensor_hour','{:.1f}'),
 ('Response','Median offline detection delay (s), N=2','dev_delay_median_s','test_delay_median_s','{:.2f}'),
 ('Response','Mean offline detection delay (s), N=2','dev_delay_mean_s','test_delay_mean_s','{:.2f}'),
]
for group,metric,dc,tc,fmt in metric_specs:
    r={'Criterion':group,'Metric':metric}
    for _,x in comparison.iterrows():
        r[x['model']+' — Development']=fmt.format(x[dc])
        r[x['model']+' — Test']=fmt.format(x[tc])
    rows.append(r)
for metric,col,fmt in [
 ('AUPRC (test)','test_auprc','{:.3f}'),
 ('AUROC (test)','test_auroc','{:.3f}'),
 ('Sensitivity at EER (test, %)','test_sensitivity','{:.1%}'),
 ('Specificity at EER (test, %)','test_specificity','{:.1%}'),
 ('Precision at EER (test)','test_precision','{:.3f}'),
 ('F1 at EER (test)','test_f1','{:.3f}'),
]:
    rows.append({'Metric':metric, **{x['model']:fmt.format(x[col]) for _,x in comparison.iterrows()}})
report = pd.DataFrame(rows[:len(metric_specs)])
window_test = pd.DataFrame(rows[len(metric_specs):])
report.to_csv(COMPARE_OUT/'R2_TABLE_DEVELOPMENT_VS_TEST.csv',index=False)
window_test.to_csv(COMPARE_OUT/'R2_TABLE_WINDOW_TEST_ALL_METRICS.csv',index=False)
report.to_latex(COMPARE_OUT/'R2_TABLE_DEVELOPMENT_VS_TEST.tex',index=False,escape=True)
window_test.to_latex(COMPARE_OUT/'R2_TABLE_WINDOW_TEST_ALL_METRICS.tex',index=False,escape=True)
display(Markdown('### Table — Deployment evidence (development and test; N=2 episodes)'))
display(report.set_index(['Criterion','Metric']))
display(Markdown('### Table — Held-out window metrics (same locked EER policy)'))
display(window_test.set_index('Metric'))
print('Saved CSV and LaTeX tables to', COMPARE_OUT)

# A readable paired-bar figure for Overleaf; includes exact values above the bars.
labels=comparison.model.to_list()
x=np.arange(len(labels));bw=.34
fig,ax=plt.subplots(figsize=(8.6,4.7))
colors={'development':'#426f87','test':'#d38b51'}
for offset,key,label,color in [(-bw/2,'dev_auprc','Development OOF',colors['development']),
                               (bw/2,'test_auprc','Held-out test',colors['test'])]:
    vals=comparison[key].to_numpy()
    bs=ax.bar(x+offset,vals,width=bw,label=label,color=color)
    ax.bar_label(bs,fmt='%.3f',padding=3,fontsize=9)
ax.set_xticks(x,labels);ax.set_ylabel('AUPRC (higher is better)')
ax.set_ylim(0,0.82);ax.set_axisbelow(True);ax.yaxis.grid(alpha=.17)
ax.legend(frameon=False,loc='upper right')
ax.set_title('Development vs held-out AUPRC — C6 / GYRO')
fig.tight_layout()
for ext in ('pdf','png'):
    fig.savefig(COMPARE_OUT/f'R2_FIG_Development_Test_AUPRC.{ext}',dpi=300,bbox_inches='tight')
plt.show()

# Two panels: development and test. Both share axes to discourage visual misinterpretation.
model_colors={'TinierHAR':'#2b7184','Ensemble':'#bd743c','ReStep CNN':'#79599f'}
fig,axs=plt.subplots(1,2,figsize=(11.5,4.6),sharex=True,sharey=True)
for ax,split in zip(axs,['dev','test']):
    for _,r in comparison.iterrows():
        ax.scatter(r[f'{split}_false_per_sensor_hour'],r[f'{split}_episode_sensitivity_pct'],
                   color=model_colors[r['model']],s=115,zorder=3,edgecolor='white',linewidth=1.1)
        ax.annotate(f"{r[f'{split}_episodes_detected']}/{r[f'{split}_episodes_total']}",
                    (r[f'{split}_false_per_sensor_hour'],r[f'{split}_episode_sensitivity_pct']),
                    xytext=(5,7),textcoords='offset points',fontsize=8)
    ax.set_title('Development OOF' if split=='dev' else 'Held-out test')
    ax.set_xlabel('False detection events per sensor-hour (lower is better)')
    ax.grid(alpha=.20);ax.set_axisbelow(True)
axs[0].set_ylabel('Episode sensitivity, N=2 (%) (higher is better)')
all_x=np.r_[comparison.dev_false_per_sensor_hour.values,comparison.test_false_per_sensor_hour.values]
all_y=np.r_[comparison.dev_episode_sensitivity_pct.values,comparison.test_episode_sensitivity_pct.values]
axs[0].set_xlim(max(0,all_x.min()-8),all_x.max()+10)
axs[0].set_ylim(max(0,all_y.min()-5),min(100,all_y.max()+6))
fig.legend(handles=[Line2D([0],[0],marker='o',linestyle='',color=v,markersize=8,label=k)
                    for k,v in model_colors.items()],loc='lower center',ncol=3,frameon=False,
           bbox_to_anchor=(.5,-.055))
fig.suptitle('N=2 episode detection vs false-detection burden',y=1.03)
fig.tight_layout(rect=[0,.04,1,1])
for ext in ('pdf','png'):
    fig.savefig(COMPARE_OUT/f'R2_FIG_Episode_Detection_Tradeoff.{ext}',dpi=300,bbox_inches='tight')
plt.show()

fig,axs=plt.subplots(1,2,figsize=(11.4,4.2))
for ax,dev_col,test_col,ylabel,fmt in [
 (axs[0],'dev_delay_median_s','test_delay_median_s','Median offline detection delay (s)','%.2f'),
 (axs[1],'dev_false_per_sensor_hour','test_false_per_sensor_hour','False detection events / sensor-hour','%.1f')]:
    for offset,col,label,color in [(-.17,dev_col,'Development OOF','#426f87'),(.17,test_col,'Held-out test','#d38b51')]:
        bars=ax.bar(x+offset,comparison[col].to_numpy(),width=.34,label=label,color=color)
        ax.bar_label(bars,fmt=fmt,padding=3,fontsize=8)
    ax.set_xticks(x,labels,rotation=12,ha='right')
    ax.set_ylabel(ylabel);ax.set_axisbelow(True);ax.yaxis.grid(alpha=.16)
    ax.set_ylim(0,float(max(comparison[dev_col].max(),comparison[test_col].max()))*1.22)
axs[0].legend(frameon=False,fontsize=9)
fig.suptitle('N=2 offline response and false detection burden',y=1.025)
fig.tight_layout()
for ext in ('pdf','png'):
    fig.savefig(COMPARE_OUT/f'R2_FIG_Delay_And_False_Rate.{ext}',dpi=300,bbox_inches='tight')
plt.show()

# CPU benchmark is optional for reproducing saved classification/episode metrics.
# Set RESTEP_RUN_CPU_BENCHMARK=1 to measure on this machine with original checkpoints.
import os
BENCHMARK_RERUN = args.benchmark
if BENCHMARK_RERUN:
    COMPARE_OUT = COMPARE_OUT / "local_rebenchmark"
    COMPARE_OUT.mkdir(parents=True, exist_ok=True)
    # Optional, but recommended for a quantitative answer to computational-cost feedback.
    # Works with the pinned project source tree already installed by the ReStep setup scripts.
    import time, sys, os
    import torch
    sys.path.insert(0,str(ROOT/'src'))
    from restep.models import make_torch
    from restep.core import run_dir

    torch.set_num_threads(1) # reproducible single-thread baseline (not an Android benchmark)
    SEED=42
    FOLDS=list(range(1,6))
    BENCH_WARMUP=20
    BENCH_REPEATS=100
    BENCH_INPUT=np.zeros((1,120,3),dtype=np.float32) # a two-second GYRO window (60 Hz)
    BENCH_INPUT[0,:,0]=np.sin(np.arange(120,dtype=np.float32)*.08)

    def build_input(name):
        # Original torch_input() from src/restep/models.py
        if name=='tinierhar': return torch.from_numpy(BENCH_INPUT[:,None,:,:].copy())
        return torch.from_numpy(BENCH_INPUT.transpose(0,2,1).copy())

    profile=[]
    for architecture in ['tinierhar','restep_cnn']:
        model=make_torch(architecture,3,ROOT).cpu().eval()
        params=sum(p.numel() for p in model.parameters())
        x_input=build_input(architecture)
        for fold in FOLDS:
            ckpt=run_dir(ROOT,architecture,'C6','GYRO',fold,SEED)/'model.pt'
            if not ckpt.is_file():
                raise FileNotFoundError(f'Missing saved checkpoint {ckpt}; no numbers invented.')
            state=torch.load(ckpt,map_location='cpu',weights_only=True)
            model.load_state_dict(state,strict=True)
            with torch.inference_mode():
                for _ in range(BENCH_WARMUP): _=model(x_input)
                durations=[]
                for _ in range(BENCH_REPEATS):
                    t0=time.perf_counter();_=model(x_input)
                    durations.append((time.perf_counter()-t0)*1000)
            profile.append(dict(architecture=architecture,fold=fold,parameters=params,
                                checkpoint_bytes=ckpt.stat().st_size,
                                median_ms=np.median(durations),p95_ms=np.percentile(durations,95)))
    checkpoint_profiles=pd.DataFrame(profile)
    checkpoint_profiles.to_csv(COMPARE_OUT/'R2_CHECKPOINT_CPU_PROFILE.csv',index=False)
    # Measure the full evaluation workload, sequentially, with each of the five saved checkpoints.
    # This more faithfully represents repeated forward passes than summing independent medians.
    loaded={}
    for arch in ['tinierhar','restep_cnn']:
        models=[]
        for fold in FOLDS:
            m=make_torch(arch,3,ROOT).cpu().eval()
            ckpt=run_dir(ROOT,arch,'C6','GYRO',fold,SEED)/'model.pt'
            m.load_state_dict(torch.load(ckpt,map_location='cpu',weights_only=True),strict=True)
            models.append(m)
        loaded[arch]=models

    def timed_system(architectures):
        ix={a:build_input(a) for a in set(architectures)}
        with torch.inference_mode():
            for _ in range(BENCH_WARMUP):
                for a in architectures:
                    for m in loaded[a]: _=m(ix[a])
            times=[]
            for _ in range(BENCH_REPEATS):
                start=time.perf_counter()
                for a in architectures:
                    for m in loaded[a]: _=m(ix[a])
                times.append((time.perf_counter()-start)*1000)
        return np.median(times),np.percentile(times,95)

    system_workloads=[('TinierHAR',['tinierhar']),('Ensemble',['tinierhar','restep_cnn']),('ReStep CNN',['restep_cnn'])]
    cost_rows=[]
    for label,archs in system_workloads:
        med,p95=timed_system(archs)
        cost_rows.append(dict(model=label,architectures=len(archs),model_evaluations=5*len(archs),
             parameters_per_architecture=' + '.join(str(int(checkpoint_profiles.loc[checkpoint_profiles.architecture.eq(a),'parameters'].iloc[0])) for a in archs),
             # Five checkpoint files are kept for each architecture in the evaluated setup.
             total_checkpoint_mb=sum(checkpoint_profiles.loc[checkpoint_profiles.architecture.eq(a),'checkpoint_bytes'].sum() for a in archs)/1e6,
             median_cpu_ms_per_decision=float(med),p95_cpu_ms_per_decision=float(p95),
             median_fraction_of_500ms=float(med/500)))
    cost=pd.DataFrame(cost_rows)
    cost.to_csv(COMPARE_OUT/'R2_TABLE_CPU_COST.csv',index=False)
    cost.to_latex(COMPARE_OUT/'R2_TABLE_CPU_COST.tex',index=False,escape=True)
    display(cost.set_index('model'))
    # Readable CPU latency plot: show the measured medians and p95 on a data-scale axis.
    # The 500 ms cadence is stated in the caption instead of drawing it as a horizontal
    # reference line. A 500-ms line makes millisecond-scale differences appear squashed.
    fig,ax=plt.subplots(figsize=(11.3,6.3))
    xx=np.arange(len(cost),dtype=float)
    med=cost.median_cpu_ms_per_decision.to_numpy(float)
    p95=cost.p95_cpu_ms_per_decision.to_numpy(float)
    assert np.isfinite(med).all() and np.isfinite(p95).all()
    assert (med >= 0).all() and (p95 >= med).all(), 'Invalid latency statistics'
    colors=['#3a7789','#c58a55','#856eab']
    bars=ax.bar(xx,med,color=colors,width=.51,alpha=.78,label='Median')
    ax.errorbar(xx,med,yerr=np.vstack([np.zeros(len(med)),p95-med]),
                fmt='none',ecolor='#272b35',elinewidth=2.1,capsize=8,
                capthick=2.1,label='95th percentile (upper whisker)',zorder=5)
    span=max(float(p95.max()),1.0)
    # Five-millisecond tick spacing makes the short whisker intervals easier to read.
    # If the measured range is below 5 ms, use finer 1-ms ticks instead.
    from matplotlib.ticker import MultipleLocator
    ax.set_ylim(0,span*1.20 + (5 if span >= 5 else 1))
    ax.yaxis.set_major_locator(MultipleLocator(5 if span >= 5 else 1))
    for j,(m,q) in enumerate(zip(med,p95)):
        ax.text(j,q+span*.045,f'p95: {q:.2f} ms',ha='center',va='bottom',fontsize=10,
                fontweight='semibold',color='#272b35')
        ax.text(j,max(m*.5,span*.045),f'{m:.2f}',ha='center',va='center',
                color='white',fontweight='semibold',fontsize=10)
    ax.set_xticks(xx,cost.model.to_list(),fontsize=11)
    ax.set_ylabel('CPU inference time per decision (ms)',fontsize=11)
    ax.set_title('CPU inference time — evaluated checkpoint systems',pad=14)
    ax.grid(axis='y',alpha=.18)
    ax.set_axisbelow(True)
    ax.legend(frameon=False,loc='upper left')
    fig.text(.5,.013,'Processing cadence: 500 ms. Axis is scaled to measured latencies; CPU measurements are not phone timings.',
             ha='center',fontsize=9,color='#4e5159')
    fig.tight_layout(rect=[0,.05,1,1])
    for ext in ('pdf','png'):
        fig.savefig(COMPARE_OUT/f'R2_FIG_CPU_Inference_Comparison.{ext}',dpi=300,bbox_inches='tight')
    plt.show()
    print('Compute measurements saved:',COMPARE_OUT)
else:
    COMPARE_OUT = COMPARE_OUT / "report_replay"
    COMPARE_OUT.mkdir(parents=True, exist_ok=True)
    saved_cost = ROOT/'results/episode/computational_cost.csv'
    cost = pd.read_csv(saved_cost) if saved_cost.is_file() else None
    if cost is not None:
        print('Loaded the recovered GP1 Table 38 benchmark; not a new benchmark.')
        display(cost.set_index('model'))
    else:
        print('CPU measurements unavailable. Continue with classification and episode results only.')

# A single compact decision table with development values and held-out test values
# explicitly shown side-by-side. Computational metrics require the CPU cell above.


assert set(comparison['model']) == {'TinierHAR','Ensemble','ReStep CNN'}
compare_order=['TinierHAR','Ensemble','ReStep CNN']
C = comparison.set_index('model').loc[compare_order]

specs=[
 ('Detection','Development AUPRC','dev_auprc',None,'{:.3f}'),
 ('Detection','Held-out test AUPRC',None,'test_auprc','{:.3f}'),
 ('Detection','Held-out test AUROC',None,'test_auroc','{:.3f}'),
 ('Detection','Held-out test F1 (EER)',None,'test_f1','{:.3f}'),
 ('Detection','Held-out test sensitivity (EER)',None,'test_sensitivity','{:.1%}'),
 ('Detection','Held-out test specificity (EER)',None,'test_specificity','{:.1%}'),
 ('Detection','Detected ankle-episodes, N=2 (dev / test)','dev_episodes_detected','test_episodes_detected','int'),
 ('Detection','False detections per sensor-hour, N=2 (dev / test)','dev_false_per_sensor_hour','test_false_per_sensor_hour','{:.1f}'),
 ('Response time','Median offline detection delay, s, N=2 (dev / test)','dev_delay_median_s','test_delay_median_s','{:.2f}'),
]
rows=[]
for group,metric,dkey,tkey,fmt in specs:
    row={'Criterion':group,'Metric':metric}
    for model in compare_order:
        data=C.loc[model]
        if fmt=='int':
            value=f"{int(data[dkey])}/{int(data['dev_episodes_total'])} / {int(data[tkey])}/{int(data['test_episodes_total'])}"
        elif dkey and tkey:
            value=f"{fmt.format(data[dkey])} / {fmt.format(data[tkey])}"
        else:
            value=fmt.format(data[dkey or tkey])
        row[model]=value
    rows.append(row)

# These architectural figures are from the exact evaluation arrangement;
# counts are NOT claims of measured device execution or battery use.
rows.append({'Criterion':'Computational cost','Metric':'Architectures per prediction',
             'TinierHAR':'1','Ensemble':'2','ReStep CNN':'1'})
rows.append({'Criterion':'Computational cost','Metric':'Checkpoint forwards per prediction (tested setup)',
             'TinierHAR':'5','Ensemble':'10','ReStep CNN':'5'})
if 'cost' in globals() and isinstance(cost,pd.DataFrame) and set(compare_order).issubset(set(cost.model)):
    costs=cost.set_index('model').loc[compare_order]
    for metric,col,fmt in [('CPU latency, median (ms)','median_cpu_ms_per_decision','{:.2f}'),
                           ('CPU latency, p95 (ms)','p95_cpu_ms_per_decision','{:.2f}'),
                           ('Checkpoint files (MB)','total_checkpoint_mb','{:.3f}')]:
        rows.append({'Criterion':'Computational cost','Metric':metric,
                     **{m:fmt.format(costs.loc[m,col]) for m in compare_order}})
    rows.append({'Criterion':'Computational cost','Metric':'Parameters per architecture',
                 **{m:str(costs.loc[m,'parameters_per_architecture']) for m in compare_order}})
else:
    rows.append({'Criterion':'Computational cost','Metric':'CPU latency (ms)',
                 **{m:'Not measured — run Section 9' for m in compare_order}})

r2_decision = pd.DataFrame(rows)
r2_decision.to_csv(COMPARE_OUT/'R2_decision_table.csv',index=False)
r2_decision.to_latex(COMPARE_OUT/'R2_decision_table.tex',index=False,escape=True)
display(Markdown('### Release 2 decision table — all three dimensions'))
display(r2_decision.set_index(['Criterion','Metric']))
print('Saved:', COMPARE_OUT/'R2_decision_table.csv')

from matplotlib.patches import FancyBboxPatch
import matplotlib.pyplot as plt

flow_nodes=[
 ('108 single settings + 270 two-model ensembles','378 evaluated settings · C1–C6, ACC/GYRO/ACC+GYRO'),
 ('C3–C6 eligible for side-independent operation','252 eligible settings · 72 single + 180 ensemble'),
 ('Highest pooled development AUPRC','Ensemble selected · 0.681 (development OOF)'),
 ('Architecture-balanced shortlist locked','8 systems evaluated on held-out participants'),
 ('Post-review deployment assessment','3 candidates · detection / response time / computation'),
 ('Release 2 candidate: TinierHAR C6–GYRO','Engineering recommendation · Android validation pending'),
]
fig,ax=plt.subplots(figsize=(11,9.5));ax.set_xlim(0,10);ax.set_ylim(-0.5,12.1);ax.axis('off')
ys=[11.2,9.15,7.10,5.05,3.0,.95]
for i,((heading,detail),y) in enumerate(zip(flow_nodes,ys)):
    fill=('#e9f1f4' if i<3 else '#f6eee7')
    if i in (2,5): fill='#e6eeea'
    patch=FancyBboxPatch((.7,y-.67),8.6,1.43,boxstyle='round,pad=.12,rounding_size=.17',
                         fc=fill,ec='#637683',lw=1.2)
    ax.add_patch(patch)
    ax.text(5,y+.31,heading,ha='center',va='center',fontsize=12,fontweight='bold',color='#253947')
    ax.text(5,y-.22,detail,ha='center',va='center',fontsize=10,color='#495c67')
    if i<5:
        ax.annotate('',xy=(5,ys[i+1]+.80),xytext=(5,y-.75),
                    arrowprops={'arrowstyle':'-|>','lw':1.6,'color':'#70858d','mutation_scale':16})
# Stage A/B are identified by the captions and the change in fill color;
# avoid separate stage headings that collide with the boxes in PDF export.
fig.tight_layout(pad=.7)
for ext in ('png','pdf'):
    fig.savefig(COMPARE_OUT/f'R2_selection_flow.{ext}',dpi=300,bbox_inches='tight')
plt.show()

from matplotlib.lines import Line2D
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator
model_colors={'TinierHAR':'#2b7184','Ensemble':'#bf7844','ReStep CNN':'#795c9f'}
models=['TinierHAR','Ensemble','ReStep CNN']
C=comparison.set_index('model').loc[models]
fig,axs=plt.subplots(2,2,figsize=(14.2,10.2))
xx=np.arange(3);width=.33
# Panel A — AUPRC. Two split series, no model-status labels.
ax=axs[0,0]
for offset,col,label,color in [(-width/2,'dev_auprc','Development','#487f95'),
                                (width/2,'test_auprc','Held-out test','#dc9866')]:
    bar=ax.bar(xx+offset,C[col],width=width,label=label,color=color)
    ax.bar_label(bar,fmt='%.3f',padding=3,fontsize=9)
ax.set_xticks(xx,models);ax.set_ylabel('AUPRC');ax.set_ylim(0,.82)
ax.set_title('A. Detection performance · AUPRC',loc='left',fontweight='bold')
ax.legend(frameon=False,fontsize=9,loc='upper right');ax.grid(axis='y',alpha=.13);ax.set_axisbelow(True)
# Panel B — episode trade-off, separately distinguish dev/test by marker.
ax=axs[0,1]
for model in models:
    r=C.loc[model]
    for split,marker in [('dev','o'),('test','s')]:
        ax.scatter(r[f'{split}_false_per_sensor_hour'],r[f'{split}_episode_sensitivity_pct'],
                   c=model_colors[model],s=100,marker=marker,edgecolors='white',linewidths=.7,zorder=3)
        ax.annotate(f"{int(r[f'{split}_episodes_detected'])}/{int(r[f'{split}_episodes_total'])}",
                    (r[f'{split}_false_per_sensor_hour'],r[f'{split}_episode_sensitivity_pct']),
                    xytext=(4,5 if split=='dev' else -15),textcoords='offset points',fontsize=8)
ax.set_title('B. N=2 episodes vs false detections',loc='left',fontweight='bold')
ax.set_xlabel('False detections / sensor-hour ↓');ax.set_ylabel('Episode sensitivity (%) ↑')
ax.grid(alpha=.15);ax.set_axisbelow(True)
split_legend=ax.legend(handles=[Line2D([0],[0],marker='o',lw=0,color='#666',label='Development'),
                  Line2D([0],[0],marker='s',lw=0,color='#666',label='Held-out test')],
          frameon=False,fontsize=8,loc='lower right')
ax.add_artist(split_legend)
ax.legend(handles=[Line2D([0],[0],marker='o',lw=0,color=model_colors[m],label=m) for m in models],
          frameon=False,fontsize=8,loc='upper right',title='Models',title_fontsize=9)
# Panel C — Offline delay by split.
ax=axs[1,0]
for off,col,label,color in [(-width/2,'dev_delay_median_s','Development','#487f95'),
                            (width/2,'test_delay_median_s','Held-out test','#dc9866')]:
    bars=ax.bar(xx+off,C[col],width=width,color=color,label=label)
    ax.bar_label(bars,fmt='%.2f',padding=3,fontsize=9)
ax.set_xticks(xx,models);ax.set_ylim(0,2.45)
ax.set_ylabel('Median offline detection delay (s)')
ax.set_title('C. Response time · N=2',loc='left',fontweight='bold')
ax.grid(axis='y',alpha=.15);ax.set_axisbelow(True)
# Panel D — Actual profiling only. Zoom to observed values; whiskers show p95.
ax=axs[1,1]
if 'cost' in globals() and isinstance(cost,pd.DataFrame) and set(models).issubset(set(cost.model)):
    c=cost.set_index('model').loc[models]
    med=c.median_cpu_ms_per_decision.to_numpy(float)
    p95=c.p95_cpu_ms_per_decision.to_numpy(float)
    assert np.isfinite(med).all() and np.isfinite(p95).all() and np.all(p95>=med)
    ax.bar(xx,med,color=[model_colors[m] for m in models],alpha=.82,width=.53)
    ax.errorbar(xx,med,yerr=np.vstack([np.zeros(3),p95-med]),fmt='none',
                ecolor='#242c37',elinewidth=2.2,capsize=7,capthick=2,zorder=4)
    span=max(float(p95.max()),1)
    ax.set_ylim(0,span*1.25+(2 if span>=5 else .6))
    ax.yaxis.set_major_locator(MultipleLocator(5 if span>=5 else 1))
    for j,(v,q) in enumerate(zip(med,p95)):
        ax.annotate(f'{v:.2f} / {q:.2f} ms',xy=(j,q),xytext=(0,9),
                    textcoords='offset points',ha='center',fontsize=8)
else:
    ax.text(.5,.55,'CPU profiling not yet run',ha='center',va='center',
            fontsize=13,fontweight='bold',transform=ax.transAxes)
    ax.text(.5,.42,'Run Section 9 to display measured latency',ha='center',
            va='center',fontsize=10,transform=ax.transAxes)
    ax.set_xticks([]);ax.set_yticks([])
ax.set_title('D. Computation · CPU median and p95',loc='left',fontweight='bold')
if len(ax.get_xticks())==3:ax.set_xticks(xx,models)
ax.set_ylabel('CPU inference time per decision (ms)')
ax.grid(axis='y',alpha=.15);ax.set_axisbelow(True)
fig.suptitle('Release 2 · Three-criteria model comparison',fontsize=16,y=.995,fontweight='bold')
fig.text(.5,.01,'Same C6–GYRO inputs · Development OOF vs held-out test · CPU results depend on the profiling machine',
         ha='center',fontsize=9,color='#515b65')
fig.tight_layout(rect=(0,.025,1,.965),h_pad=2.7,w_pad=2)
for ext in ('png','pdf'):
    fig.savefig(COMPARE_OUT/f'R2_three_criteria.{ext}',dpi=300,bbox_inches='tight')
plt.show()

lines=[
 '# FoG detector comparison — numbers sheet',
 '',
 'Source: locked development singles/ensembles CSVs, held-out test overall.csv, 11_episode_evaluation.py episode audit.',
 'All candidates: C6, GYRO. EER thresholds were selected on development data.',
 'N=2 event confirmation is supplementary and retrospective. All episode counts are per-ankle opportunities.',
 'Development episode metrics use OOF probabilities; held-out test uses five averaged fold checkpoints per architecture.',
 '',
 '| Metric | TinierHAR | Ensemble | ReStep CNN |',
 '|:--|--:|--:|--:|',
]
for metric,column,fmt in [
 ('Development AUPRC','dev_auprc','{:.4f}'),('Development AUROC','dev_auroc','{:.4f}'),
 ('Held-out test AUPRC','test_auprc','{:.4f}'),('Held-out test AUROC','test_auroc','{:.4f}'),
 ('Test sensitivity (EER)','test_sensitivity','{:.1%}'),('Test specificity (EER)','test_specificity','{:.1%}'),
 ('Test precision (EER)','test_precision','{:.4f}'),('Test F1 (EER)','test_f1','{:.4f}'),
 ('Dev false detections / sensor-hour (N=2)','dev_false_per_sensor_hour','{:.1f}'),
 ('Test false detections / sensor-hour (N=2)','test_false_per_sensor_hour','{:.1f}'),
 ('Dev median offline delay (N=2), s','dev_delay_median_s','{:.2f}'),
 ('Test median offline delay (N=2), s','test_delay_median_s','{:.2f}'),
]:
    lines.append('| '+metric+' | '+' | '.join(fmt.format(C.loc[m,column]) for m in models)+' |')
for split in ('dev','test'):
    lines.append('| '+f'{split.title()} detected ankle-episodes, N=2'+' | '+' | '.join(
        f"{int(C.loc[m,f'{split}_episodes_detected'])}/{int(C.loc[m,f'{split}_episodes_total'])}" for m in models)+' |')
lines.extend(['','## Deployment distinction',
 'Original experimental selection: Ensemble, chosen by predefined development AUPRC.',
 'Proposed Release 2 deployment: TinierHAR, a post-review engineering assessment; not the original AUPRC winner.',
 'ReStep CNN: team-developed architecture, evaluated independently and in the ensemble.',
 'Computational benchmark is not a phone/BLE/watch cue-time or battery test.'])
if 'cost' in globals() and isinstance(cost,pd.DataFrame) and set(models).issubset(set(cost.model)):
    c=cost.set_index('model').loc[models]
    lines+=['','## Single-thread CPU benchmark (' + ('measured on this runtime' if BENCHMARK_RERUN else 'historical saved measurements; not rerun') + ')']
    for m in models:
        lines.append(f"- {m}: median {c.loc[m,'median_cpu_ms_per_decision']:.2f} ms; p95 {c.loc[m,'p95_cpu_ms_per_decision']:.2f} ms; {int(c.loc[m,'model_evaluations'])} checkpoint evaluations")
else:
    lines+=['','## CPU benchmark','Not run in this session. Do not quote timings from another machine as ReStep measurements.']
(COMPARE_OUT/'numbers_sheet.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
print('Saved:',COMPARE_OUT/'numbers_sheet.md')
print('New figures:',COMPARE_OUT/'R2_selection_flow.png',COMPARE_OUT/'R2_three_criteria.png',sep='\n')

# Retrospective development-only window-labeling sensitivity; exactly the frozen 3 candidates.

from sklearn.metrics import average_precision_score, roc_auc_score, precision_score, recall_score, f1_score, confusion_matrix
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

SENS_OUT = OUT / 'label_threshold_sensitivity'
SENS_OUT.mkdir(parents=True, exist_ok=True)
SENS_MODELS = [
    ('TinierHAR','C6|GYRO|tinierhar'),
    ('Ensemble','C6|GYRO|tinierhar+restep_cnn'),
    ('ReStep CNN','C6|GYRO|restep_cnn'),
]
assert set(sid for _,sid in SENS_MODELS).issubset({x['system_id'] for x in systems})
reference = pd.concat([_dev_single[['system_id','auprc']],_dev_ensemble[['system_id','auprc']]],ignore_index=True)
sens_rows=[];prevalence_checks=[]
for label,sid in SENS_MODELS:
    candidate = next(s for s in systems if s['system_id']==sid)
    d = load_dev_predictions(candidate).copy()
    assert {'fog_proportion','true_label','probability','side','window_index'}.issubset(d.columns), (label,list(d))
    assert d.side.isin(['L','R']).all() and d.probability.between(0,1).all()
    prop=d.fog_proportion.to_numpy(float)
    assert np.isfinite(prop).all() and ((prop>=0)&(prop<=1)).all()
    original=d.true_label.to_numpy(int)
    y50=(prop>=.50).astype(int)
    np.testing.assert_array_equal(y50,original,err_msg=f'{label}: stored 50% labels do not match sample occupancy')
    assert not d.duplicated(KEY+['side']).any(),label
    n_independent_windows=len(d.drop_duplicates(KEY))
    assert len(d)==2*n_independent_windows, f'{label}: expected independent observations from both ankles'
    assert d.groupby(KEY,dropna=False).fog_proportion.nunique().eq(1).all(),f'{label}: inconsistent sample labels across ankles'
    probability=d.probability.to_numpy(float)
    expected=reference.loc[reference.system_id.eq(sid),'auprc']
    assert len(expected)==1,label
    baseline_ap=average_precision_score(y50,probability)
    assert abs(baseline_ap-float(expected.iloc[0])) < 1e-8, (label,baseline_ap,float(expected.iloc[0]))
    threshold=float(candidate['thresholds']['eer'])
    pred=(probability>=threshold).astype(int)
    prevalence_checks.append((label,len(d),n_independent_windows,int(y50.sum())))
    for pct,cutoff in [('50%',.50),('25%',.25)]:
        y=(prop>=cutoff).astype(int)
        assert len(np.unique(y))==2, (label,pct,'one class only')
        tn,fp,fn,tp=confusion_matrix(y,pred,labels=[0,1]).ravel()
        sens_rows.append(dict(model=label,system_id=sid,label_rule=pct,minimum_fog_fraction=cutoff,
            ankle_window_evaluations=len(d),unique_time_windows=n_independent_windows,
            positive_ankle_windows=int(y.sum()),negative_ankle_windows=int((1-y).sum()),
            positive_prevalence_pct=100*y.mean(),auprc=average_precision_score(y,probability),
            auroc=roc_auc_score(y,probability),sensitivity=recall_score(y,pred,zero_division=0),
            specificity=tn/(tn+fp),precision=precision_score(y,pred,zero_division=0),
            f1=f1_score(y,pred,zero_division=0),true_positives=int(tp),false_positives=int(fp),
            true_negatives=int(tn),false_negatives=int(fn),fixed_eer_threshold=threshold))

sens = pd.DataFrame(sens_rows)
assert sens.shape[0]==6
assert sens.groupby('model').ankle_window_evaluations.nunique().eq(1).all()
for _model in sens.model.unique():
    _z=sens[sens.model.eq(_model)].set_index('label_rule')
    assert int(_z.loc['25%','positive_ankle_windows']) >= int(_z.loc['50%','positive_ankle_windows']), _model
# The underlying label prevalence is independent of the model; all candidates must agree.
for rule in ['25%','50%']:
    chk=sens[sens.label_rule.eq(rule)]
    assert chk.positive_ankle_windows.nunique()==chk.ankle_window_evaluations.nunique()==1,rule
sens.to_csv(SENS_OUT/'R2_dev_label_sensitivity_25_vs_50_full.csv',index=False)
sens.to_latex(SENS_OUT/'R2_dev_label_sensitivity_25_vs_50_full.tex',index=False,float_format='%.4f')
cols=['model','label_rule','positive_ankle_windows','ankle_window_evaluations','positive_prevalence_pct',
      'auprc','auroc','sensitivity','specificity','precision','f1']
compact=sens[cols].copy()
compact.to_csv(SENS_OUT/'R2_dev_label_sensitivity_25_vs_50_report.csv',index=False)
compact.to_latex(SENS_OUT/'R2_dev_label_sensitivity_25_vs_50_report.tex',index=False,float_format='%.3f')
print('50% AUPRC exactly reproduced original development ranking for all candidates.')
print('Three models, 2 label rules, unchanged predictions and original locked EER decision thresholds.')
display(compact.round(4).set_index(['model','label_rule']))

# Report-friendly two-panel figure. No test metrics and no model names with status suffixes.
model_names=['TinierHAR','Ensemble','ReStep CNN']
colors={'50%':'#4d7892','25%':'#cd9760'}
fig,axes=plt.subplots(1,2,figsize=(12.2,4.6),gridspec_kw={'width_ratios':[1,1.9]})
first=sens[sens.model.eq('TinierHAR')].set_index('label_rule')
bar=axes[0].bar([0,1],first.loc[['50%','25%'],'positive_prevalence_pct'],color=[colors['50%'],colors['25%']],width=.56)
axes[0].set_xticks([0,1],['50% labeling','25% labeling'])
axes[0].set_ylabel('Positive windows (%)')
axes[0].set_title('Development class prevalence')
axes[0].set_ylim(0,max(first.positive_prevalence_pct)*1.28)
for b in bar:
    axes[0].annotate(f'{b.get_height():.1f}%',(b.get_x()+b.get_width()/2,b.get_height()),ha='center',va='bottom',xytext=(0,5),textcoords='offset points',fontsize=10)
x=np.arange(len(model_names));width=.32
for offset,rule in [(-width/2,'50%'),(width/2,'25%')]:
    vals=[sens.loc[sens.model.eq(name)&sens.label_rule.eq(rule),'auprc'].iloc[0] for name in model_names]
    bars=axes[1].bar(x+offset,vals,width,color=colors[rule],label=rule+' labeling')
    axes[1].bar_label(bars,fmt='%.3f',padding=3,fontsize=9)
axes[1].set_xticks(x,model_names)
axes[1].set_ylabel('Development AUPRC')
axes[1].set_title('Same frozen predictions, different reference labels')
axes[1].set_ylim(0,max(sens.auprc)*1.2)
axes[1].legend(loc='upper right',frameon=False)
for ax in axes:
    ax.spines[['top','right']].set_visible(False)
    ax.grid(axis='y',alpha=.16);ax.set_axisbelow(True)
fig.suptitle('Window-labeling sensitivity analysis — development only',fontweight='bold',fontsize=13)
fig.text(.5,-.015,'Original training used 50% labels. The 25% condition relabels the same development predictions; no retraining or threshold tuning.',ha='center',fontsize=9)
fig.tight_layout(rect=[0,.02,1,.93])
for ext in ('png','pdf'):
    fig.savefig(SENS_OUT/f'R2_dev_label_25_vs_50.{ext}',dpi=300,bbox_inches='tight')
plt.show()
print('Saved sensitivity table and PNG/PDF:',SENS_OUT)

# TinierHAR-focused Chapter 5 figures: matches the original ReStep CNN figure style.
# Run after Sections 1-12. Uses saved development/test predictions and locked thresholds.
# No training, new inference, or threshold fitting.
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from sklearn.metrics import precision_recall_curve, roc_curve

fig_dir = OUT / 'chapter5_report'
fig_dir.mkdir(parents=True, exist_ok=True)

sid = 'C6|GYRO|tinierhar'
s = next((s for s in systems if s['system_id'] == sid), None)
assert s is not None, 'Locked TinierHAR C6/GYRO not found'
dev = load_dev_predictions(s)
test = load_test_predictions(s)
for part, d in [('development', dev), ('test', test)]:
    assert {'true_label', 'probability'}.issubset(d.columns), part
    assert d['probability'].between(0, 1).all(), part
    assert d['true_label'].isin([0, 1]).all(), part

y_dev = dev['true_label'].to_numpy(dtype=int)
p_dev = dev['probability'].to_numpy(dtype=float)
y_test = test['true_label'].to_numpy(dtype=int)
p_test = test['probability'].to_numpy(dtype=float)
assert len(y_dev) == 14686 and len(y_test) == 5318, (len(y_dev), len(y_test))

rules = [('EER', 'eer'), ('Max-F1', 'max_f1'), ('G-Mean', 'gmean')]
markers = {'EER': 'o', 'Max-F1': '^', 'G-Mean': 'o'}  # triangle for Max-F1
blues = {'EER': '#245784', 'Max-F1': '#4e88b5', 'G-Mean': '#90b7d0'}
thresholds = {name: float(s['thresholds'][key]) for name, key in rules}
for name, expected in [('EER', 0.530), ('G-Mean', 0.546), ('Max-F1', 0.615)]:
    assert abs(thresholds[name] - expected) < 0.002, (name, thresholds[name])

# Local style only; don't change how earlier notebook figures are drawn.
with plt.rc_context({'font.family': 'serif', 'font.serif': ['DejaVu Serif'],
                     'font.size': 9, 'axes.titlesize': 10, 'axes.labelsize': 9,
                     'axes.spines.top': False, 'axes.spines.right': False,
                     'savefig.facecolor': 'white'}):

    def save_fig(fig, stem):
        fig.savefig(fig_dir / f'{stem}.png', dpi=300, bbox_inches='tight')
        fig.savefig(fig_dir / f'{stem}.pdf', bbox_inches='tight')
        plt.show()
        print('Saved:', fig_dir / f'{stem}.png')

    def metrics_at_threshold(y, p, t):
        label = p >= t
        tp = np.sum(label & (y == 1)); fp = np.sum(label & (y == 0))
        fn = np.sum(~label & (y == 1)); tn = np.sum(~label & (y == 0))
        precision = tp / (tp + fp) if tp + fp else 1.
        sensitivity = tp / (tp + fn) if tp + fn else 0.
        f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 0.
        fpr = fp / (fp + tn) if fp + tn else 0.
        return precision, sensitivity, f1, fpr

    # Figure 1: precision / sensitivity / F1 over thresholds (same visual as original Fig. 55).
    steps = np.linspace(0, 1, 401)
    scores = np.array([metrics_at_threshold(y_dev, p_dev, t)[:3] for t in steps])
    fig, ax = plt.subplots(figsize=(7.15, 3.20))
    ax.plot(steps, scores[:, 0], label='Precision', color='#285d8c', lw=1.4)
    ax.plot(steps, scores[:, 1], label='Sensitivity', color='#6ba1d0', lw=1.4)
    ax.plot(steps, scores[:, 2], label='F1', color='#a3c6dd', lw=1.4)
    ax.set(xlabel='Probability threshold', ylabel='Metric', xlim=(0, 1), ylim=(0, 1.03))
    ax.legend(loc='lower center', bbox_to_anchor=(0.61, 0.05), frameon=False)
    fig.tight_layout()
    save_fig(fig, 'fig_ev_tinierhar_thresholds')

    def plot_pr_roc(y, p, split, stem, show_thresholds=False):
        pr, rc, _ = precision_recall_curve(y, p)
        fpr, tpr, _ = roc_curve(y, p)
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(8.8, 3.6))
        ax1.plot(rc, pr, color='#245784', lw=1.3)
        ax2.plot(fpr, tpr, color='#245784', lw=1.3)
        ax1.axhline(np.mean(y), ls='--', color='gray', lw=1.1)
        ax2.plot([0, 1], [0, 1], ls='--', color='gray', lw=1.1)
        ax1.set(title=f'TinierHAR: {split} PR', xlabel='Recall', ylabel='Precision',
                xlim=(-0.02, 1.02), ylim=(0.18, 1.04))
        ax2.set(title=f'TinierHAR: {split} ROC', xlabel='False-positive rate',
                ylabel='Sensitivity', xlim=(-0.02, 1.02), ylim=(-0.02, 1.04))
        if show_thresholds:
            legend = []
            for name, _ in rules:
                precision, sensitivity, _, fp = metrics_at_threshold(y, p, thresholds[name])
                col, marker = blues[name], markers[name]
                ax1.scatter(sensitivity, precision, color=col, marker=marker, s=36, zorder=4)
                ax2.scatter(fp, sensitivity, color=col, marker=marker, s=36, zorder=4)
                legend.append(Line2D([], [], ls='', marker=marker, color=col, ms=5,
                                     label=name))
            ax1.legend(handles=legend, loc='upper right', frameon=False, fontsize=8)
            ax2.legend(handles=legend, loc='upper left', frameon=False, fontsize=8)
        fig.tight_layout()
        save_fig(fig, stem)

    # Figure 2: PR/ROC with EER, Max-F1 (triangle), G-Mean markers (original Fig. 56 style).
    plot_pr_roc(y_dev, p_dev, 'development', 'fig_ev_tinierhar_dev_curves', True)
    # Figure 3: test PR/ROC with no markers (original Fig. 57 style).
    plot_pr_roc(y_test, p_test, 'test', 'fig_ev_tinierhar_test_curves')

print('Three TinierHAR figures (PNG + PDF) available in:', fig_dir)

# 14.1 Nine candidate/threshold combinations on DEVELOPMENT ONLY, with N=2.
# This is a retrospective robustness analysis, NOT an independent test or a new threshold fit.
from copy import deepcopy
from sklearn.metrics import average_precision_score, roc_auc_score
import numpy as np
import pandas as pd


assert all(k in globals() for k in ('ROOT','OUT','systems','DEV_EPISODES',
                                    'load_dev_predictions','evaluate_system','summarize',
                                    'dev_summary')), 'Run 11_episode_evaluation.py up to Section 13 first.'

JOINT_OUT = OUT / 'joint_model_threshold_dev'
JOINT_OUT.mkdir(parents=True, exist_ok=True)
CANDIDATES = [
    ('Ensemble', 'C6|GYRO|tinierhar+restep_cnn'),
    ('TinierHAR', 'C6|GYRO|tinierhar'),
    ('ReStep CNN', 'C6|GYRO|restep_cnn'),
]
THRESHOLD_RULES = [('EER', 'eer'), ('G-Mean', 'gmean'), ('Max-F1', 'max_f1')]
SYS_BY_ID = {s['system_id']: s for s in systems}
assert len(SYS_BY_ID) == 8, 'Expected all eight original locked systems'
assert len({sid for _,sid in CANDIDATES}) == 3

records=[]
for name, sid in CANDIDATES:
    original=SYS_BY_ID[sid]
    assert set(['eer','gmean','max_f1']).issubset(original['thresholds']), (name, original['thresholds'])
    saved_before = deepcopy(original['thresholds'])
    d = load_dev_predictions(original)            # Stored OOF probabilities, no new inference
    assert set(['true_label','probability']).issubset(d.columns)
    assert len(d) == 14686 and d.probability.between(0,1).all(), name
    labels=d.true_label.to_numpy(dtype=int)
    probabilities=d.probability.to_numpy(dtype=float)
    auprc=float(average_precision_score(labels,probabilities))
    auroc=float(roc_auc_score(labels,probabilities))

    for rule,threshold_key in THRESHOLD_RULES:
        th=float(original['thresholds'][threshold_key])
        assert np.isfinite(th) and 0 <= th <= 1, (name,rule,th)

        # Reuse the original evaluator, which explicitly reads thresholds['eer'].
        # Substitute only in a DEEP COPY. Do not alter the original lock/system.
        virtual=deepcopy(original)
        virtual['thresholds']['eer']=th
        side_rows,event_frames,_=evaluate_system(d,virtual,2,DEV_EPISODES,'development')
        metrics=summarize(pd.DataFrame(side_rows),event_frames)
        assert len(metrics)==1 and metrics.N.iloc[0]==2, (name,rule)
        r=metrics.iloc[0]
        hits=[frame for frame in event_frames
              if not frame.empty and 'event_type' in frame.columns
              and frame['event_type'].iloc[0]=='hit']
        all_hit_delays=(pd.concat(hits,ignore_index=True).delay_s.to_numpy(dtype=float)
                        if hits else np.array([],dtype=float))
        assert len(all_hit_delays)==int(r.detected)
        assert int(r.detected)+int(r.missed)==int(r.ankle_episode_opportunities)
        assert int(r.ankle_episode_opportunities)==120, (name,rule,int(r.ankle_episode_opportunities))
        assert np.isclose(float(r.per_sensor_hours),2.10,atol=0.02), (name,rule,r.per_sensor_hours)
        records.append(dict(
            model=name, system_id=sid, threshold_rule=rule, threshold=th,
            confirmation_windows=2, development_auprc=auprc,
            development_auroc=auroc, ankle_episodes=int(r.ankle_episode_opportunities),
            episodes_detected=int(r.detected), episodes_missed=int(r.missed),
            episode_sensitivity_pct=float(r.episode_sensitivity_pct),
            false_detection_events=int(r.false_alarms),
            sensor_hours=float(r.per_sensor_hours),
            false_detections_per_sensor_hour=float(r.false_alarms_per_hour),
            median_delay_s=float(r.delay_median_s),
            p90_delay_s=(float(np.percentile(all_hit_delays,90))
                         if all_hit_delays.size else np.nan),
            networks_per_decision=5*len(original['members'])
        ))

    assert original['thresholds']==saved_before, 'The original lock was modified!'

JOINT=pd.DataFrame.from_records(records)
assert len(JOINT)==9 and not JOINT.duplicated(['model','threshold_rule']).any()
assert JOINT.groupby('model').development_auprc.nunique().eq(1).all(), 'AUPRC should not change with decision threshold'
assert JOINT.ankle_episodes.nunique()==1 and JOINT.sensor_hours.max()-JOINT.sensor_hours.min()<1e-8
assert set(JOINT.confirmation_windows)=={2}

# Cross-check the original EER rows against existing 11_episode_evaluation.py results; no silent changes.
for _,r in JOINT[JOINT.threshold_rule.eq('EER')].iterrows():
    prev=dev_summary.loc[(dev_summary.system==r.system_id)&(dev_summary.N==2)]
    assert len(prev)==1, ('Missing earlier EER summary',r.model)
    p=prev.iloc[0]
    assert int(p.detected)==int(r.episodes_detected), (r.model,'detected')
    assert int(p.false_alarms)==int(r.false_detection_events), (r.model,'false alarms')
    assert np.isclose(float(p.delay_median_s),r.median_delay_s), (r.model,'median delay')

# Full evidence table preserves exact values and method provenance.
full_path=JOINT_OUT/'development_nine_model_threshold_combinations.csv'
JOINT.to_csv(full_path,index=False,float_format='%.8f')

# Compact table for review/report: ONLY plain model names, no role or outcome labels.
compact=JOINT[['model','threshold_rule','threshold','episodes_detected',
               'ankle_episodes','episode_sensitivity_pct','false_detections_per_sensor_hour',
               'median_delay_s','p90_delay_s','networks_per_decision']].copy()
compact.insert(3,'episodes_detected_summary',
               compact.episodes_detected.astype(str)+'/'+compact.ankle_episodes.astype(str))
compact=compact.drop(columns=['episodes_detected','ankle_episodes'])
compact=compact.rename(columns={
    'model':'Model','threshold_rule':'Rule','threshold':'Threshold',
    'episodes_detected_summary':'Detected','episode_sensitivity_pct':'Episode recall (%)',
    'false_detections_per_sensor_hour':'False/h','median_delay_s':'Median delay (s)',
    'p90_delay_s':'P90 delay (s)','networks_per_decision':'Networks'})
compact.to_csv(JOINT_OUT/'development_nine_combinations_compact.csv',index=False)
compact.to_latex(JOINT_OUT/'development_nine_combinations_compact.tex',index=False,
                 escape=True,float_format='%.2f')

print('DEVELOPMENT-ONLY: 3 models x 3 previously fitted threshold rules, N=2; no retraining.')
print('Same model has identical AUPRC for all its thresholds by construction.')
display(compact.round({'Threshold':3, 'Episode recall (%)':1, 'False/h':1,
                       'Median delay (s)':2,'P90 delay (s)':2}))
print('Saved full and compact tables to:',JOINT_OUT)
print('These nine rows support a retrospective threshold-robustness comparison;')
print('they do not establish a prospective winner or new held-out validation.')

from copy import deepcopy
from restep.evaluation import threshold
s=next(x for x in json.loads((ROOT/'config/finalists.json').read_text())['systems'] if x['system_id']=='C6|GYRO|tinierhar')
d=pd.read_csv(ROOT/s['prediction_file']); eps=pd.read_csv(ROOT/'data/processed/dev/fog_episodes.csv');eps['offset_time']=eps.onset_time+eps.duration_s
assert d.groupby('subjectID').fold.nunique().eq(1).all()
rows=[]; fold_rows=[]
for rule in ['eer','gmean','max_f1']:
    for mode in ['locked','crossfitted']:
        x=d.copy(); v=deepcopy(s)
        if mode=='locked': v['thresholds']['eer']=s['thresholds'][rule]
        else:
            # Use fold-specific binary decisions; a subject belongs to only one fold.
            # The original evaluator compares these decisions to 0.5; alarm timing is unchanged.
            for f in sorted(d.fold.unique()):
                train=d.fold.ne(f); held=~train
                t=threshold(d.loc[train,'true_label'],d.loc[train,'probability'],rule)
                x.loc[held,'probability']=(d.loc[held,'probability']>=t).astype(float)
                fold_rows.append(dict(rule=rule,fold=f,threshold=t))
            v['thresholds']['eer']=.5
        rr,details,_=evaluate_system(x,v,2,eps,'development')
        m=summarize(pd.DataFrame(rr),details).iloc[0]
        delays=pd.concat([z for z in details if not z.empty and z.event_type.iloc[0]=='hit']).delay_s
        rows.append(dict(rule=rule,mode=mode,detected=int(m.detected),opportunities=int(m.ankle_episode_opportunities),false_alarms=int(m.false_alarms),false_per_sensor_hour=m.false_alarms_per_hour,median_delay_s=m.delay_median_s,p90_delay_s=np.percentile(delays,90)))
out=pd.DataFrame(rows)

threshold_table=out.copy()
threshold_table.to_csv(OUT/'threshold_comparison.csv',index=False)
pd.DataFrame(fold_rows).to_csv(OUT/'fold_thresholds.csv',index=False)
print('Cross-fitted and locked episode thresholds:')
display(threshold_table)

# Compare the regenerated evaluation against the supplied study tables if present.
for actual, filename, keys in [(dev_summary,'development.csv',['system','N']),
        (summary,'test.csv',['system','N']), (JOINT,'model_threshold_comparison.csv',['model','threshold_rule']),
        (sens,'label_sensitivity.csv',['model','label_rule']),
        (threshold_table,'threshold_comparison.csv',['rule','mode'])]:
    reference=ROOT/'results/episode'/filename
    if reference.exists():
        ref=pd.read_csv(reference).sort_values(keys).reset_index(drop=True)
        computed=actual.sort_values(keys).reset_index(drop=True)[ref.columns]
        pd.testing.assert_frame_equal(computed,ref,check_dtype=False,atol=1e-7,rtol=0)
        print('PASS:',filename,len(ref),'rows')
