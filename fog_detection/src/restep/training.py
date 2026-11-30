from pathlib import Path
import copy,gc,json,random,time
import numpy as np
import pandas as pd
from .core import *
from .models import make_torch,make_keras,torch_input,predict_model,rotate_oday,SOURCES

def epoch_training_data(name,X,y,ch,idx,cfg,mod,fold,epoch,seed,sc):
    xx,yy=configuration(X,y,ch,idx,cfg,mod,fold,epoch,seed);xx=normalize(xx,sc)
    if name=='oday_cnn':
        xx=np.concatenate([xx,rotate_oday(xx,seed+10000*fold)]);yy=np.concatenate([yy,yy])
    return xx,yy

def train_one(root,name,cfg,mod,fold,epoch_limit=None,diagnostic=False):
    root=Path(root);p=load_protocol(root);seed=p['seed'];s=splits(root)
    X,y,ch,meta=load_data(root,'dev');idx=fold_indices(meta,s,fold,'train');vi=fold_indices(meta,s,fold,'validation');hi=fold_indices(meta,s,fold,'held_out')
    folder=(root/'diagnostics' if diagnostic else root)/'runs'/name/cfg/mod/f'fold_{fold}'/f'seed_{seed}'
    folder.mkdir(parents=True,exist_ok=True)
    fingerprint=run_fingerprint(root,name,cfg,mod,fold)
    if (folder/'COMPLETE.json').exists():
        complete=json.loads((folder/'COMPLETE.json').read_text())
        if complete['fingerprint']!=fingerprint:raise RuntimeError('Cached run fingerprint differs; do not overwrite '+str(folder))
        for file,expected in complete['artifact_sha256'].items():
            if digest(folder/file)!=expected:raise RuntimeError('Cached artifact differs: '+str(folder/file))
        return json.loads((folder/'run_info.json').read_text())
    random.seed(seed);np.random.seed(seed)
    base,base_y=configuration(X,y,ch,idx,cfg,mod,fold,seed=seed);sc=normalization(name,base)
    val,val_y=eval_inputs(X,y,ch,vi,cfg,mod);val=normalize(val,sc)
    train_x,train_y=epoch_training_data(name,X,y,ch,idx,cfg,mod,fold,0,seed,sc)
    counts=class_counts(train_y);ratio=counts['w_fog'];save_scaler(folder/'scaler.npz',sc)
    settings=p['training'][name];epochs=epoch_limit or settings['max_epochs'];batch=settings['batch_size'];history=[];best=float('inf');wait=0;best_epoch=0
    info={'model':name,'configuration':cfg,'modality':mod,'fold':fold,'seed':seed,'loss_policy':'fold_class_weighted','loss_normalization':'fixed training-set mean weight; mean weighted per-example loss','class_counts_after_label_preserving_augmentation':counts,'configuration_counts_before_oday_rotation':class_counts(base_y),'train_subjects':s['cv_assignments'][str(fold)]['train_subjects'],'validation_subjects':s['cv_assignments'][str(fold)]['validation_subjects'],'held_out_subjects':s['cv_assignments'][str(fold)]['held_out_subjects'],'early_stopping_participants':'validation','validation_loss':'unweighted','scaler':sc['kind'],'settings':settings,'source_commits':{k:v[1] for k,v in SOURCES.items()},'fingerprint':fingerprint,'diagnostic_only':diagnostic}
    write_json(folder/'run_info.json',info)
    if name in ['borzi_cnn','oday_cnn']:
        import tensorflow as tf
        tf.keras.backend.clear_session();tf.keras.utils.set_random_seed(seed)
        model=make_keras(name,base.shape[-1],root)
        opt=(tf.keras.optimizers.AdamW(learning_rate=settings['learning_rate'],weight_decay=settings['weight_decay']) if name=='borzi_cnn' else tf.keras.optimizers.Adam(learning_rate=settings['learning_rate']))
        @tf.function(reduce_retracing=True)
        def step(xb,yb,wb):
            with tf.GradientTape() as tape:
                prob=model(xb,training=True)
                raw=tf.keras.losses.binary_crossentropy(tf.reshape(yb,[-1,1]),prob)
                loss=tf.reduce_mean(raw*wb)
                if model.losses:loss=loss+tf.add_n(model.losses)
            gradients=tape.gradient(loss,model.trainable_variables);opt.apply_gradients(zip(gradients,model.trainable_variables));return loss
        for epoch in range(epochs):
            xx,yy=epoch_training_data(name,X,y,ch,idx,cfg,mod,fold,epoch,seed,sc);ww=sample_weights(yy,ratio);order=np.random.default_rng(seed+epoch).permutation(len(yy));total=0.
            for a in range(0,len(yy),batch):
                k=order[a:a+batch];loss=step(xx[k],yy[k].astype('float32'),ww[k]);total+=float(loss)*len(k)
            val_total=0.
            for a in range(0,len(val_y),batch):
                prob=model(val[a:a+batch],training=False)
                raw=tf.keras.losses.binary_crossentropy(val_y[a:a+batch,None].astype('float32'),prob)
                val_total+=float(tf.reduce_sum(raw))
            vl=val_total/len(val_y)
            if model.losses:vl+=float(tf.add_n(model.losses))
            history.append({'epoch':epoch+1,'train_loss':total/len(yy),'val_loss':vl,'learning_rate':float(opt.learning_rate.numpy())})
            if vl < best-settings.get('min_delta',0):best=vl;wait=0;best_epoch=epoch+1;model.save(folder/'model.keras')
            else:wait+=1
            if wait>=settings['patience']:break
        model=tf.keras.models.load_model(folder/'model.keras',compile=False);device='cpu'
    else:
        import torch
        import torch.nn.functional as F
        torch.manual_seed(seed)
        if torch.cuda.is_available():torch.cuda.manual_seed_all(seed)
        device='cuda' if torch.cuda.is_available() else 'cpu';model=make_torch(name,base.shape[-1],root).to(device)
        opt=torch.optim.AdamW(model.parameters(),lr=settings['learning_rate'],weight_decay=settings['weight_decay'])
        scheduler=torch.optim.lr_scheduler.ReduceLROnPlateau(opt,mode='min',factor=settings['lr_factor'],patience=settings['lr_patience'])
        from torch.utils.data import TensorDataset,DataLoader
        for epoch in range(epochs):
            xx,yy=epoch_training_data(name,X,y,ch,idx,cfg,mod,fold,epoch,seed,sc);ww=sample_weights(yy,ratio)
            dataset=TensorDataset(torch.from_numpy(torch_input(xx,name)),torch.from_numpy(yy),torch.from_numpy(ww))
            loader=DataLoader(dataset,batch_size=batch,shuffle=True,generator=torch.Generator().manual_seed(seed+epoch))
            model.train();total=0.
            for xb,yb,wb in loader:
                xb,yb,wb=xb.to(device),yb.to(device),wb.to(device);opt.zero_grad();logits=model(xb)
                raw=F.binary_cross_entropy_with_logits(logits,yb.float(),reduction='none') if name=='restep_cnn' else F.cross_entropy(logits,yb,reduction='none')
                loss=(raw*wb).mean();loss.backward();opt.step();total+=loss.item()*len(yb)
            model.eval();val_total=0.;val_input=torch_input(val,name)
            with torch.inference_mode():
                for a in range(0,len(val_y),batch):
                    logits=model(torch.from_numpy(val_input[a:a+batch]).to(device));target=torch.from_numpy(val_y[a:a+batch]).to(device)
                    raw=F.binary_cross_entropy_with_logits(logits,target.float(),reduction='sum') if name=='restep_cnn' else F.cross_entropy(logits,target,reduction='sum')
                    val_total+=float(raw)
            vl=val_total/len(val_y)
            history.append({'epoch':epoch+1,'train_loss':total/len(yy),'val_loss':vl,'learning_rate':opt.param_groups[0]['lr']})
            if vl<best-settings.get('min_delta',0):best=vl;wait=0;best_epoch=epoch+1;torch.save(model.state_dict(),folder/'model.pt')
            else:wait+=1
            scheduler.step(vl)
            if wait>=settings['patience']:break
        model.load_state_dict(torch.load(folder/'model.pt',map_location=device,weights_only=True))
    rows=[]
    for side in ['L','R']:
        xx=select_ankle(X[hi],ch,side,mod)
        if cfg=='C5' and side=='L':xx=reflect(xx,mod)
        prob=predict_model(name,model,normalize(xx,sc),batch,device)
        frame=meta.iloc[hi].copy();frame['true_label']=y[hi];frame['probability']=prob;frame['side']=side;frame['fold']=fold
        rows.append(frame)
    pd.concat(rows,ignore_index=True).to_csv(folder/'predictions.csv',index=False);pd.DataFrame(history).to_csv(folder/'history.csv',index=False)
    info.update(best_epoch=best_epoch,best_validation_loss=best,epochs_run=len(history));write_json(folder/'run_info.json',info)
    files=['model.keras' if name in ['borzi_cnn','oday_cnn'] else 'model.pt','scaler.npz','predictions.csv','history.csv','run_info.json']
    write_json(folder/'COMPLETE.json',{'fingerprint':fingerprint,'diagnostic_only':diagnostic,'artifact_sha256':{file:digest(folder/file) for file in files}})
    del model;gc.collect()
    if name in ['borzi_cnn','oday_cnn']:tf.keras.backend.clear_session()
    elif torch.cuda.is_available():torch.cuda.empty_cache()
    return info

def train_grid(root,models=None,configurations=None,modalities=None,folds=None):
    done=[]
    for name in models or MODELS:
        for cfg in configurations or CONFIGS:
            for mod in modalities or MODALITIES:
                for fold in folds or range(1,6):
                    print(name,cfg,mod,fold,flush=True);done.append(train_one(root,name,cfg,mod,fold))
    return pd.DataFrame(done)

def test_finalists(root,n_boot=1000):
    from .evaluation import metrics,ranking,bootstrap_participants
    root=Path(root);lockpath=root/'config/finalists.json'
    if not lockpath.exists():raise PermissionError('Freeze finalists before opening test data.')
    lock=json.loads(lockpath.read_text());assert lock['protocol_hash']==canonical_hash(load_protocol(root))
    used=root/'results/test/lock_used.json'
    if used.exists() and json.loads(used.read_text())!=lock:raise RuntimeError('Existing test results belong to a different lock; preserve them in their study version.')
    write_json(root/'results/test/lock_used.json',lock)
    X,y,ch,meta=load_data(root,'test',allow_test=True);p=load_protocol(root);cache={};results=[];sides=[];cis=[];individual=[]
    for system in lock['systems']:
        cfg,mod=system['configuration'],system['modality'];member_frames=[]
        for name in system['members']:
            key=(name,cfg,mod)
            if key not in cache:
                rows=[]
                for side in ['L','R']:
                    xx=select_ankle(X,ch,side,mod)
                    if cfg=='C5' and side=='L':xx=reflect(xx,mod)
                    pp=[]
                    for fold in range(1,6):
                        folder=run_dir(root,name,cfg,mod,fold,p['seed']);complete=json.loads((folder/'COMPLETE.json').read_text())
                        assert complete['fingerprint']==run_fingerprint(root,name,cfg,mod,fold)
                        assert not complete['diagnostic_only']
                        for file,expected in complete['artifact_sha256'].items():assert digest(folder/file)==expected,'Artifact checksum mismatch'
                        sc=read_scaler(folder/'scaler.npz');z=normalize(xx,sc)
                        if name in ['borzi_cnn','oday_cnn']:
                            import tensorflow as tf
                            tf.keras.backend.clear_session();model=tf.keras.models.load_model(folder/'model.keras',compile=False);device='cpu'
                        else:
                            import torch
                            device='cuda' if torch.cuda.is_available() else 'cpu';model=make_torch(name,xx.shape[-1],root).to(device);model.load_state_dict(torch.load(folder/'model.pt',map_location=device,weights_only=True))
                        pp.append(predict_model(name,model,z,512,device));del model
                    f=meta.copy();f['side']=side;f['true_label']=y;f['probability']=np.mean(pp,axis=0);rows.append(f)
                cache[key]=pd.concat(rows,ignore_index=True)
            member_frames.append(cache[key])
        f=member_frames[0].copy();f['probability']=np.mean([x.probability.to_numpy() for x in member_frames],axis=0)
        f.to_csv(root/'results/test'/f'{canonical_hash(system["system_id"])[:16]}_probabilities.csv',index=False)
        for rule,t in system['thresholds'].items():
            ident={'system_id':system['system_id'],'strategy':rule,'threshold':t}
            results.append(dict(ident,**metrics(f.true_label,f.probability,t)))
            for side,g in f.groupby('side'):sides.append(dict(ident,side=side,**metrics(g.true_label,g.probability,t)))
            for (subject,side),g in f.groupby(['subjectID','side']):individual.append(dict(ident,subjectID=subject,side=side,**metrics(g.true_label,g.probability,t)))
            ci=bootstrap_participants(f,t,n_boot);ci['system_id']=system['system_id'];ci['strategy']=rule;cis.append(ci)
    for name,data in [('overall',results),('per_side',sides),('per_participant_side',individual)]:pd.DataFrame(data).to_csv(root/'results/test'/f'{name}.csv',index=False)
    pd.concat(cis,ignore_index=True).to_csv(root/'results/test/confidence_intervals.csv',index=False)
    return pd.DataFrame(results)
