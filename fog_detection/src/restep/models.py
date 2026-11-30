"""Published model adapters and the study CNN. All model weights initialize afresh."""
from pathlib import Path
import importlib.util,json,subprocess,sys
import numpy as np
import yaml

SOURCES={
 'borzi':('https://github.com/Lu1g1n0/FoG-detection-using-a-single-ankle-mounted-sensor.git','2b2277eda53051142cc8198a8e0c0a3f61f2de0b'),
 'oday':('https://github.com/stanfordnmbl/imu-fog-detection.git','e95687842801ca3565463486a50d562fff44d182'),
 'tiny':('https://github.com/zhaxidele/TinierHAR.git','f2f1bbd7305689c374fb38cbb7ce853e7cefbb3f'),
 'whar':('https://github.com/teco-kit/whar-models.git','4ac57a8ec688eb96b5660c759403ba58d2c77f6c')}

def _verify_source_checkout(dest,commit):
    # Drive-mounted filesystems can lose Git's executable bits. Ignore only that
    # metadata; retain the pinned commit and tracked-content integrity checks.
    git=['git','-c','core.fileMode=false','-C',str(dest)]
    actual=subprocess.check_output(git+['rev-parse','HEAD'],text=True).strip()
    if actual!=commit:
        raise RuntimeError(f'Unexpected source revision in {dest}: {actual}; expected {commit}')
    result=subprocess.run(git+['diff','--no-ext-diff','--quiet','HEAD','--'])
    if result.returncode==1:
        changed=subprocess.check_output(git+['diff','--no-ext-diff','--name-status','HEAD','--'],text=True).strip()
        raise RuntimeError(f'Tracked source content differs from the pinned commit in {dest}:\n{changed}\n'
                           'File-permission differences are already ignored. Preserve and inspect these edits before retrying.')
    result.check_returncode()

def fetch_sources(root, keys=None):
    out={}
    for key,(url,commit) in SOURCES.items():
        if keys is not None and key not in keys:continue
        dest=Path(root)/'.local/upstream'/key
        if not (dest/'.git').exists():dest.parent.mkdir(parents=True,exist_ok=True);subprocess.run(['git','clone','--quiet',url,str(dest)],check=True)
        subprocess.run(['git','-c','core.fileMode=false','-C',str(dest),'checkout','--quiet','--detach',commit],check=True)
        _verify_source_checkout(dest,commit)
        out[key]={'url':url,'commit':commit}
    return out

def source_dir(root,key):
    p=Path(root)/'.local/upstream'/key
    if not p.exists():raise FileNotFoundError(f'Run model source setup first: {p}')
    return p

def make_torch(name,channels,root):
    import torch
    from torch import nn
    if name=='restep_cnn':
        class ReferenceCNN(nn.Module):
            def __init__(self):
                super().__init__();blocks=[];prev=channels
                for i,(out,kernel) in enumerate([(16,7),(32,5),(64,3)]):
                    blocks.extend([nn.Conv1d(prev,out,kernel,padding=kernel//2,bias=False),nn.BatchNorm1d(out),nn.ReLU()])
                    if i<2:blocks.append(nn.MaxPool1d(2))
                    prev=out
                self.features=nn.Sequential(*blocks);self.pool=nn.AdaptiveAvgPool1d(1);self.drop=nn.Dropout(.3);self.head=nn.Linear(64,1)
            def forward(self,x):return self.head(self.drop(self.pool(self.features(x)).squeeze(-1))).squeeze(-1)
        return ReferenceCNN()
    if name=='causal_tcn':
        from pytorch_tcn import TCN
        class CausalTCN(nn.Module):
            def __init__(self):
                super().__init__();self.tcn=TCN(num_inputs=channels,num_channels=[32,32,32],kernel_size=3,dropout=.1,causal=True,input_shape='NCL',use_norm='weight_norm');self.classifier=nn.Linear(32,2)
            def forward(self,x):return self.classifier(self.tcn(x)[:,:,-1])
        return CausalTCN()
    if name=='tinierhar':
        repo=source_dir(root,'tiny');sys.path.insert(0,str(repo))
        from models.TinierHAR import TinierHAR_Model
        cfg=yaml.safe_load((repo/'configs/model.yaml').read_text())['tinierhar']
        return TinierHAR_Model(input_shape=(1,1,120,channels),nb_classes=2,filter_scaling_factor=1,config=cfg)
    if name=='tca':
        sys.path.insert(0,str(source_dir(root,'whar')/'src'))
        from whar_models import WHARModelID,build_model
        return build_model(WHARModelID.TRIPLE_CROSS_DOMAIN_ATTENTION,input_channels=channels,window_length=120,num_classes=2)
    raise ValueError(name)

def torch_input(X,name):
    return np.ascontiguousarray(X[:,None,:,:] if name=='tinierhar' else X.transpose(0,2,1),dtype='float32')

def make_keras(name,channels,root):
    import tensorflow as tf
    for device in tf.config.list_physical_devices('GPU'):
        try:tf.config.experimental.set_memory_growth(device,True)
        except RuntimeError:pass  # already configured in this session
    if name=='oday_cnn':
        code=source_dir(root,'oday')/'code';sys.path.insert(0,str(code))
        spec=importlib.util.spec_from_file_location('restep_oday_original',code/'model.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        return module.init_model(n_timesteps=120,n_features=channels)
    if name!='borzi_cnn':raise ValueError(name)
    cfg=json.loads((source_dir(root,'borzi')/'model.json').read_text())
    inputs=tf.keras.Input(shape=(120,channels));x=inputs
    # Reconstruct the released Keras-2 JSON in current Keras; preserve layer configuration.
    for info in cfg['config']['layers']:
        kind,c=info['class_name'],dict(info['config'])
        if kind=='InputLayer':continue
        activation=c.get('activation')
        if isinstance(activation,dict):
            if activation['class_name']!='ReLU':raise ValueError('Unrecognized serialized activation')
            a=activation['config'];assert a.get('max_value') is None and a.get('negative_slope',0)==0 and a.get('threshold',0)==0
            c['activation']='relu'
        # Keras-2 input shape metadata is represented by the new Input above.
        c.pop('batch_input_shape',None);c.pop('batch_shape',None)
        layer=getattr(tf.keras.layers,kind).from_config(c);x=layer(x)
    model=tf.keras.Model(inputs,x,name='borzi_cnn_retrained')
    assert model.output_shape==(None,1)
    return model

def rotate_oday(X,seed):
    from transforms3d.axangles import axangle2mat
    rng=np.random.default_rng(seed);out=X.copy()
    for i in range(len(out)):
        matrix=axangle2mat(rng.uniform(-1,1,3),rng.uniform(-np.pi/12,np.pi/12))
        for start in range(0,out.shape[2],3):out[i,:,start:start+3]=out[i,:,start:start+3]@matrix
    return out

def predict_model(name,model,X,batch_size=512,device='cpu'):
    if name in ['borzi_cnn','oday_cnn']:
        return np.concatenate([np.asarray(model(X[i:i+batch_size],training=False)).reshape(-1) for i in range(0,len(X),batch_size)])
    import torch
    model.eval();out=[];z=torch_input(X,name)
    with torch.inference_mode():
        for i in range(0,len(z),batch_size):
            logits=model(torch.from_numpy(z[i:i+batch_size]).to(device))
            p=torch.sigmoid(logits) if name=='restep_cnn' else torch.softmax(logits,dim=1)[:,1]
            out.append(p.detach().cpu().numpy())
    return np.concatenate(out)
