from pathlib import Path
import hashlib, json, shutil
import numpy as np
import pandas as pd
import yaml

MODELS = ['borzi_cnn', 'oday_cnn', 'tinierhar', 'tca', 'causal_tcn', 'restep_cnn']
CONFIGS = ['C1','C2','C3','C4','C5','C6']
MODALITIES = ['ACC','GYRO','ACC+GYRO']

def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(2**20),b''): h.update(block)
    return h.hexdigest()

def load_protocol(root):
    return yaml.safe_load((Path(root)/'config/protocol.yaml').read_text())

def canonical_hash(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()

def write_json(path,obj):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp'); tmp.write_text(json.dumps(obj,indent=2,allow_nan=False));tmp.replace(path)

def setup(root):
    """Create local generated-output directories and freeze the active protocol."""
    root=Path(root)
    for name in ['data/processed/dev','data/processed/test','data/audit','runs',
                 'results/development','results/test','results/episode',
                 '.local/report/tables','.local/report/figures','.local/upstream']:
        (root/name).mkdir(parents=True,exist_ok=True)
    p=load_protocol(root)
    snapshot=root/'.local/protocol_snapshot.json'
    if snapshot.exists():
        if json.loads(snapshot.read_text()) != p:
            raise RuntimeError('Protocol differs from its local snapshot; use a fresh workspace.')
    else:write_json(snapshot,p)
    return root

def validate_splits(s):
    dev,test=set(s['development_subjects']),set(s['test_subjects'])
    assert len(dev)==16 and len(test)==6 and not dev&test
    held=[]
    for a in s['cv_assignments'].values():
        t,v,h=[set(a[k]) for k in ['train_subjects','validation_subjects','held_out_subjects']]
        assert not t&v and not t&h and not v&h
        assert t|v|h==dev and not (t|v|h)&test
        held.extend(h)
    assert sorted(held)==sorted(dev)
    return s

def splits(root):return validate_splits(json.loads((Path(root)/'config/splits.json').read_text()))

def load_data(root,partition='dev',allow_test=False):
    root=Path(root)
    if partition=='test' and not allow_test:raise PermissionError('Test data requires the frozen-finalist evaluation entry point.')
    folder=root/'data/processed'/partition
    with np.load(folder/'fogstar_ankle_windows.npz',allow_pickle=False) as z:
        X=z['X'].astype('float32');y=z['y'].astype('int64');channels=z['channels'].astype(str).tolist()
        if 'fog_samples' in z:assert np.array_equal(y,(z['fog_samples'].mean(axis=1)>=.5).astype(int))
    meta=pd.read_csv(folder/'window_metadata.csv').reset_index(drop=True)
    meta['window_index']=np.arange(len(meta))
    assert len(X)==len(y)==len(meta) and X.shape[1:]==(120,12)
    assert np.isfinite(X).all() and set(np.unique(y))=={0,1}
    assert np.abs(X.mean(axis=1)).max()<1e-4
    s=splits(root);expected=set(s['development_subjects' if partition=='dev' else 'test_subjects'])
    assert set(meta.subjectID.astype(int))==expected
    return X,y,channels,meta

def fold_indices(meta,s,fold,role):
    key={'train':'train_subjects','validation':'validation_subjects','held_out':'held_out_subjects'}[role]
    return np.flatnonzero(meta.subjectID.isin(s['cv_assignments'][str(fold)][key]).to_numpy())

def select_ankle(X,channels,side,modality):
    suffix={'ACC':['acc_x','acc_y','acc_z'],'GYRO':['gyro_x','gyro_y','gyro_z'],'ACC+GYRO':['acc_x','acc_y','acc_z','gyro_x','gyro_y','gyro_z']}[modality]
    return np.ascontiguousarray(X[:,:,[channels.index(f'ankle{side}_{x}') for x in suffix]])

def reflect(X,modality):
    signs={'ACC':[1,1,-1],'GYRO':[-1,-1,1],'ACC+GYRO':[1,1,-1,-1,-1,1]}[modality]
    return X*np.asarray(signs,dtype='float32')

def configuration(X,y,channels,indices,cfg,mod,fold,epoch=0,seed=42):
    indices=np.asarray(indices);L=select_ankle(X[indices],channels,'L',mod);R=select_ankle(X[indices],channels,'R',mod);labels=y[indices].copy()
    if cfg=='C1':return L,labels
    if cfg=='C2':return R,labels
    if cfg=='C4':
        mask=np.random.default_rng(seed+int(fold)).random(len(indices))<.5
        return np.where(mask[:,None,None],L,R),labels
    if cfg not in ['C3','C5','C6']:raise ValueError(cfg)
    if cfg=='C5':L=reflect(L,mod)
    xx=np.concatenate([L,R]);yy=np.concatenate([labels,labels])
    if cfg=='C6':
        mask=np.random.default_rng(seed+10000*int(fold)+epoch).random(len(xx))<.5
        xx[mask]=reflect(xx[mask],mod)
    return np.ascontiguousarray(xx,dtype='float32'),yy

def eval_inputs(X,y,channels,indices,cfg,mod,both=False):
    sides=['L','R'] if both or cfg not in ['C1','C2'] else (['L'] if cfg=='C1' else ['R'])
    xs=[];ys=[]
    for side in sides:
        xx=select_ankle(X[indices],channels,side,mod)
        if cfg=='C5' and side=='L':xx=reflect(xx,mod)
        xs.append(xx);ys.append(y[indices])
    return np.concatenate(xs),np.concatenate(ys)

def class_counts(y):
    y=np.asarray(y)
    if y.ndim!=1 or not np.isin(y,[0,1]).all():raise ValueError('Labels must be a binary one-dimensional array.')
    n0,n1=int((y==0).sum()),int((y==1).sum())
    if min(n0,n1)==0:raise ValueError('Both classes required; no invented or clipped class weights.')
    return {'n_nonfog':n0,'n_fog':n1,'w_nonfog':1.,'w_fog':n0/n1}

def class_weights_for_fold(y,meta,s,fold,cfg,mod,X,channels,seed=42):
    # The API chooses training rows internally, so callers cannot pass validation/test rows as training.
    assert set(meta.subjectID).issubset(set(s['development_subjects']))
    idx=fold_indices(meta,s,fold,'train')
    _,labels=configuration(X,y,channels,idx,cfg,mod,fold,seed=seed)
    info=class_counts(labels)
    info['training_subjects']=sorted(meta.iloc[idx].subjectID.unique().astype(int).tolist())
    return info

def sample_weights(y,ratio):
    raw=np.where(np.asarray(y)==1,float(ratio),1.)
    return (raw/raw.mean()).astype('float32')

def numpy_weighted_loss(per_example,y,ratio):
    w=np.where(np.asarray(y)==1,float(ratio),1.)
    return float(np.sum(w*np.asarray(per_example))/np.sum(w))

def normalization(name,train_X):
    if name=='borzi_cnn':return {'kind':'mean_centered_only'}
    if name=='oday_cnn':return {'kind':'per_window_channel_zscore'}
    return {'kind':'train_channel_zscore','mean':train_X.mean(axis=(0,1),keepdims=True),'std':np.maximum(train_X.std(axis=(0,1),keepdims=True),1e-8)}

def normalize(X,sc):
    if sc['kind']=='mean_centered_only':return np.ascontiguousarray(X,dtype='float32')
    if sc['kind']=='per_window_channel_zscore':
        return np.ascontiguousarray((X-X.mean(axis=1,keepdims=True))/(X.std(axis=1,keepdims=True)+1e-12),dtype='float32')
    return np.ascontiguousarray((X-sc['mean'])/sc['std'],dtype='float32')

def save_scaler(path,sc):
    np.savez(path,kind=np.array(sc['kind']),**{k:v for k,v in sc.items() if k!='kind'})

def read_scaler(path):
    with np.load(path,allow_pickle=False) as z:return {k:str(z[k]) if k=='kind' else z[k] for k in z.files}

def run_dir(root,name,cfg,mod,fold,seed=42):return Path(root)/'runs'/name/cfg/mod/f'fold_{fold}'/f'seed_{seed}'

def run_fingerprint(root,name,cfg,mod,fold):
    root=Path(root)
    code={name:digest(Path(__file__).resolve().parent/name) for name in ['core.py','models.py','training.py']}
    return canonical_hash({'protocol':load_protocol(root),'model':name,'cfg':cfg,'mod':mod,'fold':fold,'splits':digest(root/'config/splits.json'),'dev_inputs':digest(root/'data/processed/dev/fogstar_ankle_windows.npz'),'dev_metadata':digest(root/'data/processed/dev/window_metadata.csv'),'code':code})
