from itertools import combinations
from pathlib import Path
import json
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score,roc_auc_score,precision_recall_curve,roc_curve,confusion_matrix
from .core import MODELS,CONFIGS,MODALITIES,write_json,canonical_hash,load_protocol,splits,run_fingerprint,digest

KEYS=['fold','side','window_index','subjectID','segment_id','true_label']

def ranking(y,p):
    y,p=np.asarray(y),np.asarray(p)
    if len(np.unique(y))!=2:return {'auprc':np.nan,'auroc':np.nan}
    return {'auprc':float(average_precision_score(y,p)),'auroc':float(roc_auc_score(y,p))}

def threshold(y,p,rule):
    y,p=np.asarray(y),np.asarray(p,float)
    assert len(np.unique(y))==2 and np.isfinite(p).all()
    if rule=='max_f1':
        pr,re,th=precision_recall_curve(y,p)
        scores=2*pr[:-1]*re[:-1]/np.maximum(pr[:-1]+re[:-1],1e-15)
        idx=np.flatnonzero(np.isclose(scores,scores.max(),rtol=0,atol=1e-12))[-1]
        return float(th[idx])
    fpr,tpr,th=roc_curve(y,p,drop_intermediate=False)
    mask=np.isfinite(th)&(th>=0)&(th<=1);fpr,tpr,th=fpr[mask],tpr[mask],th[mask]
    if rule=='eer':scores=-np.abs(tpr-(1-fpr))
    elif rule=='gmean':scores=np.sqrt(tpr*(1-fpr))
    else:raise ValueError(rule)
    idx=np.flatnonzero(np.isclose(scores,scores.max(),rtol=0,atol=1e-12))
    # Deterministic ties favor greater specificity, then greater threshold.
    best=max(idx,key=lambda i:(1-fpr[i],th[i]))
    return float(th[best])

def metrics(y,p,t=None,decisions=None):
    y,p=np.asarray(y),np.asarray(p)
    pred=np.asarray(decisions) if decisions is not None else p>=t
    tn,fp,fn,tp=confusion_matrix(y,pred,labels=[0,1]).ravel()
    div=lambda a,b:float(a/b) if b else np.nan
    return dict(**ranking(y,p),sensitivity=div(tp,tp+fn),specificity=div(tn,tn+fp),precision=div(tp,tp+fp),f1=div(2*tp,2*tp+fp+fn),accuracy=div(tp+tn,len(y)),tp=int(tp),fp=int(fp),tn=int(tn),fn=int(fn))

def crossfit_thresholds(frame,rule):
    pred=np.zeros(len(frame),bool);rows=[]
    for fold in sorted(frame.fold.unique()):
        train=frame.fold!=fold;held=~train
        t=threshold(frame.loc[train,'true_label'],frame.loc[train,'probability'],rule)
        pred[held]=frame.loc[held,'probability']>=t
        rows.append({'fold':int(fold),'strategy':rule,'threshold':t})
    return metrics(frame.true_label,frame.probability,decisions=pred),pd.DataFrame(rows)

def read_oof(root,name,cfg,mod):
    frames=[];assignment=splits(root)
    dev_meta=pd.read_csv(Path(root)/'data/processed/dev/window_metadata.csv')
    with np.load(Path(root)/'data/processed/dev/fogstar_ankle_windows.npz',allow_pickle=False) as z:dev_y=z['y']
    for fold in range(1,6):
        folder=Path(root)/'runs'/name/cfg/mod/f'fold_{fold}'/'seed_42'
        if not (folder/'COMPLETE.json').exists():raise FileNotFoundError(f'Incomplete weighted run: {folder}')
        info=json.loads((folder/'run_info.json').read_text())
        assert info['loss_policy']=='fold_class_weighted' and info['early_stopping_participants']=='validation'
        complete=json.loads((folder/'COMPLETE.json').read_text());assert not complete['diagnostic_only']
        for file,expected in complete['artifact_sha256'].items():assert digest(folder/file)==expected,'Artifact checksum mismatch'
        assert info['fingerprint']==run_fingerprint(root,name,cfg,mod,fold),'Run differs from current code/data/protocol'
        a=assignment['cv_assignments'][str(fold)]
        for role in ['train','validation','held_out']:assert sorted(info[role+'_subjects'])==sorted(a[role+'_subjects'])
        f=pd.read_csv(folder/'predictions.csv');assert f.fold.eq(fold).all()
        expected=np.flatnonzero(dev_meta.subjectID.isin(a['held_out_subjects']))
        assert set(f.subjectID)==set(a['held_out_subjects']) and set(f.side)=={'L','R'}
        for side in ['L','R']:
            ss=f[f.side==side].sort_values('window_index');np.testing.assert_array_equal(ss.window_index,expected)
            np.testing.assert_array_equal(ss.true_label,dev_y[expected]);np.testing.assert_array_equal(ss.subjectID,dev_meta.iloc[expected].subjectID)
        assert np.isfinite(f.probability).all() and f.probability.between(0,1).all()
        frames.append(f)
    f=pd.concat(frames,ignore_index=True).sort_values(KEYS).reset_index(drop=True)
    assert not f.duplicated(['side','window_index']).any()
    return f

def summarize(frame,ident):
    d=dict(ident,**ranking(frame.true_label,frame.probability))
    for side in ['L','R']:
        f=frame[frame.side==side];d['auprc_'+side]=ranking(f.true_label,f.probability)['auprc']
    d['eligible_primary']=ident['configuration'] in ['C3','C4','C5','C6'] and ident['n_members']<=2
    return d

def build_development(root, replay=False):
    root=Path(root);cache=root/'results/development/probabilities';cache.mkdir(parents=True,exist_ok=True)
    rows=[];reference=None
    for name in MODELS:
        for cfg in CONFIGS:
            for mod in MODALITIES:
                path=cache/f'{cfg}_{mod.replace("+","_")}_{name}.csv'
                f=pd.read_csv(path) if replay else read_oof(root,name,cfg,mod)
                if reference is None:reference=f[KEYS].copy()
                pd.testing.assert_frame_equal(reference,f[KEYS],check_dtype=False)
                ident={'system_id':f'{cfg}|{mod}|{name}','configuration':cfg,'modality':mod,'members':name,'n_members':1}
                if not replay:f.to_csv(path,index=False)
                row=summarize(f,ident);row['prediction_file']=str(path.relative_to(root));rows.append(row)
    result=pd.DataFrame(rows).sort_values(['auprc','system_id'],ascending=[False,True]).reset_index(drop=True)
    result['rank_auprc']=np.arange(1,len(result)+1)
    if not replay:result.to_csv(root/'results/development/singles.csv',index=False)
    return result

def build_ensembles(root,include_triples=True,replay=False):
    root=Path(root);single=pd.read_csv(root/'results/development/singles.csv');cache=root/'results/development/ensemble_probabilities';cache.mkdir(parents=True,exist_ok=True)
    rows=[]
    for cfg in CONFIGS:
        for mod in MODALITIES:
            group=single[(single.configuration==cfg)&(single.modality==mod)]
            frames={r.members:pd.read_csv(root/r.prediction_file) for r in group.itertuples()}
            ref=next(iter(frames.values()))
            for f in frames.values():pd.testing.assert_frame_equal(ref[KEYS],f[KEYS],check_dtype=False)
            for n in ([2,3] if include_triples else [2]):
                for members in combinations(MODELS,n):
                    f=ref.copy();f['probability']=np.mean([frames[m].probability.to_numpy() for m in members],axis=0)
                    joined='+'.join(members);sid=f'{cfg}|{mod}|{joined}'
                    path=cache/(canonical_hash(sid)[:16]+'.csv')
                    if not replay:f.to_csv(path,index=False)
                    row=summarize(f,{'system_id':sid,'configuration':cfg,'modality':mod,'members':joined,'n_members':n});row['prediction_file']=str(path.relative_to(root))
                    row['gain_over_best_member']=row['auprc']-max(float(group[group.members==m].auprc.iloc[0]) for m in members);rows.append(row)
    result=pd.DataFrame(rows).sort_values(['auprc','system_id'],ascending=[False,True])
    if not replay:result.to_csv(root/'results/development/ensembles.csv',index=False)
    return result

def select_finalists(root):
    root=Path(root)
    s=pd.read_csv(root/'results/development/singles.csv')
    e=pd.read_csv(root/'results/development/ensembles.csv')
    order=lambda x:x.sort_values(['auprc','system_id'],ascending=[False,True])
    single=s[s.configuration.isin(['C3','C4','C5','C6']) & s.n_members.eq(1)]
    pairs=e[e.configuration.isin(['C3','C4','C5','C6']) & e.n_members.eq(2)]
    if single.auprc.isna().any() or pairs.auprc.isna().any():
        raise ValueError('Undefined development AUPRC cannot select finalists.')
    if pairs.empty:raise ValueError('No eligible development pair.')
    picks=[]
    for name in MODELS:
        candidates=single[single.members==name]
        if candidates.empty:raise ValueError(f'Missing eligible single architecture: {name}')
        picks.append(order(candidates).iloc[0])
    picks.append(order(pairs).iloc[0])
    comparator=s[s.configuration.isin(['C1','C2']) & s.n_members.eq(1)]
    if comparator.empty:raise ValueError('Missing C1/C2 comparator.')
    picks.append(order(comparator).iloc[0])
    final=order(pd.DataFrame(picks).drop_duplicates('system_id')).reset_index(drop=True)
    if len(final)!=len(MODELS)+2:raise ValueError('Expected six distinct singles, one pair and one C1/C2 comparator.')
    eligible=pd.concat([single,pairs],ignore_index=True)
    primary=str(order(eligible).iloc[0].system_id)
    if primary not in set(final.system_id):raise AssertionError('Primary system missing from shortlist.')
    return final,primary

def lock_finalists(root):
    root=Path(root);final,primary=select_finalists(root);p=load_protocol(root)
    payload={'protocol_hash':canonical_hash(p),'primary_system_id':primary,'selection_data':'development OOF only','primary_threshold':'eer','inference':p['inference'],'test_history':p['test_history'],'systems':[]}
    rows=[];fold_tables=[]
    for r in final.itertuples():
        f=pd.read_csv(root/r.prediction_file);policies={}
        for rule in ['eer','max_f1','gmean']:
            t=threshold(f.true_label,f.probability,rule);m,ft=crossfit_thresholds(f,rule)
            rows.append({'system_id':r.system_id,'strategy':rule,'final_development_threshold':t,**m})
            fold_tables.append((f'{canonical_hash(r.system_id)[:12]}_{rule}_folds.csv',ft.assign(system_id=r.system_id)))
            policies[rule]=t
        payload['systems'].append({'system_id':r.system_id,'configuration':r.configuration,'modality':r.modality,'members':r.members.split('+'),'prediction_file':r.prediction_file,'thresholds':policies})
    target=root/'config/finalists.json'
    if target.exists() and json.loads(target.read_text())!=payload:
        raise RuntimeError('Existing lock differs. Use a fresh workspace for retraining; do not overwrite the historical lock.')
    for filename,frame in fold_tables:frame.to_csv(root/'results/development'/filename,index=False)
    final.to_csv(root/'results/development/finalists.csv',index=False)
    table=pd.DataFrame(rows);table.to_csv(root/'results/development/thresholds.csv',index=False)
    write_json(root/'config/finalists.json',payload)
    return payload,table

def bootstrap_participants(frame,t,n=1000,seed=42):
    rng=np.random.default_rng(seed);groups=[g.index.to_numpy() for _,g in frame.reset_index(drop=True).groupby('subjectID')];f=frame.reset_index(drop=True);rows=[]
    for _ in range(n):
        idx=np.concatenate([groups[i] for i in rng.integers(0,len(groups),len(groups))]);a=f.iloc[idx]
        if a.true_label.nunique()<2:continue
        rows.append(metrics(a.true_label,a.probability,t))
    b=pd.DataFrame(rows);out=[]
    for metric in ['auprc','auroc','sensitivity','specificity','precision','f1','accuracy']:
        v=b[metric].dropna();out.append({'metric':metric,'low':float(v.quantile(.025)),'high':float(v.quantile(.975)),'valid_replicates':len(v)})
    return pd.DataFrame(out)
