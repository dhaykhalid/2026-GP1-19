from pathlib import Path
import numpy as np
import pandas as pd
from scipy.signal import butter,sosfilt,sosfilt_zi
from .core import splits,write_json

CHANNELS=[f'ankle{s}_{signal}_{axis}' for s in ['L','R'] for signal in ['acc','gyro'] for axis in ['x','y','z']]

def transform_raw(path):
    raw=pd.read_csv(path);raw['original_row']=np.arange(len(raw));cols=['subjectID','sessionID','taskID']
    valid=np.isfinite(raw[CHANNELS].to_numpy()).all(axis=1)
    clean=raw.loc[valid,cols+['timestamp','fog','original_row']+CHANNELS].copy()
    boundary=clean[cols].ne(clean[cols].shift()).any(axis=1)|clean.original_row.diff().ne(1)|~np.isclose(clean.timestamp.diff(),1/60,atol=1e-5,rtol=0)
    clean['segment_id']=boundary.cumsum();sos=butter(4,[.5,20.],btype='bandpass',fs=60,output='sos')
    windows=[];labels=[];meta=[];example=None
    for seg,g in clean.groupby('segment_id',sort=False):
        values=g[CHANNELS].to_numpy(float);zi=sosfilt_zi(sos)[:,:,None]*values[0][None,None,:]
        filtered,_=sosfilt(sos,values,axis=0,zi=zi);filtered=filtered.astype('float32')
        if example is None and int(g.subjectID.iloc[0])==2:
            example={'time':g.timestamp.to_numpy()[:600],'raw':values[:600,0],'filtered':filtered[:600,0],'fog':g.fog.to_numpy()[:600]}
        fg=g.fog.to_numpy(dtype='int8')
        for a in range(0,len(g)-120+1,30):
            b=a+120;windows.append(filtered[a:b]);labels.append(fg[a:b])
            meta.append({'segment_id':seg,**{c:int(g[c].iloc[0]) for c in cols},'start_time':g.timestamp.iloc[a],'end_time':g.timestamp.iloc[b-1],'start_row':int(g.original_row.iloc[a]),'end_row':int(g.original_row.iloc[b-1])})
    X=np.stack(windows);fog=np.stack(labels);y=(fog.mean(axis=1)>=.5).astype('int8');X-=X.mean(axis=1,keepdims=True)
    m=pd.DataFrame(meta);m['fog_proportion']=fog.mean(axis=1);m['fog_label']=y
    stats={'original_rows':len(raw),'removed_rows':int((~valid).sum()),'retained_rows':int(valid.sum()),'segments':int(clean.segment_id.nunique()),'windows':len(X),'fog_windows':int(y.sum()),'nonfog_windows':int((y==0).sum())}
    subjects=raw.assign(valid=valid).groupby('subjectID').agg(original_samples=('fog','size'),invalid_samples=('valid',lambda a:int((~a).sum())))
    usable=raw.loc[valid].groupby('subjectID').agg(usable_samples=('fog','size'),fog_samples=('fog','sum'))
    subjects=subjects.join(usable);subjects['usable_minutes']=subjects.usable_samples/3600;subjects['fog_seconds']=subjects.fog_samples/60
    return X,y,fog,m,stats,example,subjects.reset_index()

def preprocess(root,raw_path,rebuild=False):
    root=Path(root);X,y,fog,m,stats,example,subjects=transform_raw(raw_path);s=splits(root)
    for part,ids in [('dev',s['development_subjects']),('test',s['test_subjects'])]:
        mask=m.subjectID.isin(ids).to_numpy();folder=root/'data/processed'/part;folder.mkdir(parents=True,exist_ok=True);path=folder/'fogstar_ankle_windows.npz'
        if path.exists() and not rebuild:
            with np.load(path,allow_pickle=False) as z:
                np.testing.assert_allclose(z['X'],X[mask],rtol=0,atol=1e-5);np.testing.assert_array_equal(z['y'],y[mask]);np.testing.assert_array_equal(z['fog_samples'],fog[mask])
            old=pd.read_csv(folder/'window_metadata.csv');pd.testing.assert_frame_equal(old,m.loc[mask].reset_index(drop=True),check_dtype=False,atol=1e-10)
        else:
            np.savez_compressed(path,X=X[mask],y=y[mask],fog_samples=fog[mask],y_25=(fog[mask].mean(axis=1)>=.25).astype('int8'),channels=np.array(CHANNELS))
            m.loc[mask].to_csv(folder/'window_metadata.csv',index=False)
    write_json(root/'data/audit/preprocessing_actual_counts.json',stats)
    subjects['partition']=np.where(subjects.subjectID.isin(s['development_subjects']),'Development','Test')
    subjects.to_csv(root/'data/audit/participant_retention.csv',index=False)
    if example is not None:np.savez(root/'data/audit/filter_example.npz',**example)
    return stats


def export_episodes(root, raw_path):
    """Reconstruct the 60 Hz clinical episode boundaries from the dataset labels.

    Row indices are inclusive; episode duration is samples / 60. Window
    observability and label delays are calculated from the retained windows.
    Existing annotated boundaries are checked, never silently replaced.
    """
    root=Path(root)
    keys=['subjectID','sessionID','taskID']
    raw=pd.read_csv(raw_path,usecols=['timestamp','fog']+keys)
    boundary=(raw[keys].ne(raw[keys].shift()).any(axis=1)
              | raw.fog.ne(raw.fog.shift())
              | ~np.isclose(raw.timestamp.diff(),1/60,atol=1e-5,rtol=0))
    fog=raw[raw.fog.eq(1)].copy()
    fog['group']=boundary.cumsum().loc[fog.index]
    fog['row']=fog.index
    ep=fog.groupby('group',sort=False).agg(subjectID=('subjectID','first'),
        sessionID=('sessionID','first'),taskID=('taskID','first'),start_row=('row','min'),
        end_row=('row','max'),samples=('row','size'),onset_time=('timestamp','first')).reset_index(drop=True)
    ep.insert(0,'episode_id',np.arange(1,len(ep)+1))
    ep['duration_s']=ep.samples/60
    sp=splits(root)
    for part,ids in [('dev',sp['development_subjects']),('test',sp['test_subjects'])]:
        folder=root/'data/processed'/part
        meta=pd.read_csv(folder/'window_metadata.csv')
        rows=[]
        for e in ep[ep.subjectID.isin(ids)].to_dict('records'):
            w=meta[(meta.subjectID==e['subjectID']) & (meta.sessionID==e['sessionID']) &
                   (meta.taskID==e['taskID']) & (meta.end_row>=e['start_row']) & (meta.start_row<=e['end_row'])]
            for pct in (50,25):
                positive=w[w.fog_proportion>=pct/100]
                e[f'positive_windows_{pct}']=len(positive)
                e[f'first_label_delay_{pct}']=float(positive.end_time.min()-e['onset_time']) if len(positive) else np.nan
            e['duration_group']='<0.5 s' if e['duration_s']<.5 else ('0.5–<1 s' if e['duration_s']<1 else ('1–<2 s' if e['duration_s']<2 else '≥2 s'))
            e['observable']=bool(len(w))
            rows.append(e)
        result=pd.DataFrame(rows)
        path=folder/'fog_episodes.csv'
        if path.exists():
            original=pd.read_csv(path)
            pd.testing.assert_frame_equal(original,result[original.columns],check_dtype=False,atol=1e-9,rtol=0)
        else:result.to_csv(path,index=False)
    return len(ep)
