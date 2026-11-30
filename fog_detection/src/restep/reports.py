"""Figures and tables are computed from real inputs or completed run artifacts only."""
from pathlib import Path
import json,re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
from sklearn.metrics import precision_recall_curve,roc_curve
from .core import *

plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,'axes.spines.right':False,'pdf.fonttype':42,'svg.fonttype':'none'})
PALETTE=['#167d9a','#d97732','#6377b5','#489878','#a76791','#6e7378']

def save_figure(root,fig,name,caption):
    out=Path(root)/'.local/report/figures';out.mkdir(parents=True,exist_ok=True);fig.tight_layout()
    for ext in ['pdf','svg','png']:fig.savefig(out/f'{name}.{ext}',dpi=300,bbox_inches='tight')
    (out/f'{name}.caption.txt').write_text(caption+'\n');plt.close(fig)

def save_table(root,frame,name,caption):
    out=Path(root)/'.local/report/tables';out.mkdir(parents=True,exist_ok=True)
    frame.to_csv(out/f'{name}.csv',index=False)
    try:(out/f'{name}.tex').write_text(frame.to_latex(index=False,float_format='%.4f',escape=True))
    except ImportError:(out/f'{name}.tex').write_text('% Install jinja2 and rerun Notebook 10 to export LaTeX.\n')
    (out/f'{name}.caption.txt').write_text(caption+'\n')

def protocol_report(root):
    p=load_protocol(root)
    t=pd.DataFrame([('Dataset',p['dataset']),('Primary selection','Pooled development average precision; C3-C6 singles/pairs'),('Loss','Training-fold class-weighted cross-entropy, all six architectures'),('Primary threshold','EER; Max-F1 and G-Mean supplementary'),('Window / stride','2 s / 0.5 s'),('Seed',str(p['seed'])),('Inference','Mean probabilities of five checkpoints, then mean across architectures'),('Test history',p['test_history'])],columns=['Setting','Value'])
    save_table(root,t,'T01_protocol','Fixed revised protocol. Previously inspected test sets are disclosed; no calibration claim is made.')
    fig,axes=plt.subplots(2,3,figsize=(11,4));labels=['Preprocess recordings','Fixed participant folds','Weighted model training','Development AUPRC ranking','Ensembles + threshold lock','Held-out evaluation']
    for i,(ax,label) in enumerate(zip(axes.flat,labels)):
        ax.axis('off');ax.add_patch(FancyBboxPatch((.03,.3),.94,.42,boxstyle='round,pad=.02',facecolor='#e9f3f6',edgecolor=PALETTE[0]));ax.text(.5,.51,f'{i+1}. {label}',ha='center',va='center',wrap=True)
    for row in axes:
        for left,right in zip(row[:-1],row[1:]):
            left.annotate('',xy=(0,.51),xycoords=right.transAxes,xytext=(1,.51),textcoords=left.transAxes,arrowprops={'arrowstyle':'->','color':PALETTE[0]})
    save_figure(root,fig,'F01_pipeline','Revised ReStep workflow. Development data determine selection and thresholds; test participants do not fit model parameters or thresholds.')
    return t

def preprocessing_report(root):
    root=Path(root);stats=json.loads((root/'data/audit/preprocessing_actual_counts.json').read_text())
    save_table(root,pd.DataFrame(stats.items(),columns=['Measure','Count']),'T02_data_retention','Observed counts computed by reprocessing the original FoG-STAR recordings.')
    z=np.load(root/'data/audit/filter_example.npz');time=z['time'];fig,ax=plt.subplots(2,1,figsize=(10,4.5),sharex=True)
    ax[0].plot(time,z['raw'],color=PALETTE[1],lw=.9);ax[0].set_ylabel('Raw ACC x (g)')
    ax[1].plot(time,z['filtered'],color=PALETTE[0],lw=.9);ax[1].set_ylabel('Filtered ACC x (g)');ax[1].set_xlabel('Recording time (s)')
    save_figure(root,fig,'F02_filtering','Actual participant 2 left-ankle ACC x, same recording interval before and after the specified causal 0.5-20 Hz filter. Initial filter transient remains visible.')
    fig,ax=plt.subplots(figsize=(10,3.5));ax.plot(time,z['filtered'],color='#424b57',lw=.8)
    for i,a in enumerate(np.arange(0,3,.5)):
        start=float(time[0]+a);mask=(time>=start)&(time<start+2);label=int(z['fog'][mask].mean()>=.5)
        ax.axvspan(start,start+2,alpha=.08,color=PALETTE[label]);ax.text(start+.05,ax.get_ylim()[1]*.8,f'W{i+1}: {label}',fontsize=8,rotation=90)
    ax.set(xlabel='Recording time (s)',ylabel='Filtered ACC x (g)',xlim=(time[0],time[0]+5))
    save_figure(root,fig,'F03_windowing','Actual filtered signal with overlapping 2 s windows, 0.5 s stride. Window labels use the original annotation fraction, independent of prediction thresholds.')
    return stats

def split_report(root):
    root=Path(root);s=splits(root);X,y,ch,m=load_data(root);rows=[];ids=s['development_subjects'];matrix=[]
    for subject in ids:
        matrix.append([0 if subject in s['cv_assignments'][str(f)]['train_subjects'] else 1 if subject in s['cv_assignments'][str(f)]['validation_subjects'] else 2 for f in range(1,6)])
    for fold in range(1,6):
        for role in ['train','validation','held_out']:
            idx=fold_indices(m,s,fold,role);labels=y[idx]
            rows.append({'fold':fold,'role':role,'participants':int(m.iloc[idx].subjectID.nunique()),'windows':len(idx),'fog_windows':int(labels.sum()),'nonfog_windows':int((labels==0).sum())})
    table=pd.DataFrame(rows);save_table(root,table,'T03_fold_composition','Development windows only; each participant is outer-held-out once. These are original windows before pooling or augmentation.')
    fig,ax=plt.subplots(figsize=(7,6));im=ax.imshow(matrix,aspect='auto',cmap=matplotlib.colors.ListedColormap(['#c9e5ec','#efcc9f','#8398c7']),vmin=-.5,vmax=2.5)
    ax.set(xticks=range(5),xticklabels=range(1,6),yticks=range(len(ids)),yticklabels=ids,xlabel='Outer fold',ylabel='Development participant')
    fig.colorbar(im,ax=ax,ticks=[0,1,2]).ax.set_yticklabels(['Training','Validation','Held-out'])
    save_figure(root,fig,'F04_participant_folds','Fixed development participant assignments. Every participant and both ankles remain together in each fold role.')
    path=root/'data/audit/participant_retention.csv'
    if path.exists():
        part=pd.read_csv(path);save_table(root,part,'T04_participant_retention','Actual retained recording and FoG duration; descriptive statistics include both fixed partitions and are not model-selection results.')
        clinical=root/'data/raw/clinical_data.csv'
        if clinical.exists():
            part=part.merge(pd.read_csv(clinical),on='subjectID',how='left')
            eps=pd.concat([pd.read_csv(root/'data/processed'/p/'fog_episodes.csv') for p in ['dev','test']])
            part['recorded_freezer']=part.subjectID.isin(eps.subjectID.unique())
            agg={'participants':('subjectID','size'),'freezers':('recorded_freezer','sum'),'usable_minutes':('usable_minutes','sum'),'fog_seconds':('fog_seconds','sum')}
            for col in ['age','h_y','updrs_iii','fog_q']:
                if col in part:agg[col+'_mean']=(col,'mean')
            characteristics=part.groupby('partition').agg(**agg).reset_index();characteristics['nonfreezers']=characteristics.participants-characteristics.freezers
            save_table(root,characteristics,'T04b_partition_characteristics','Descriptive characteristics of the fixed partitions; freezer status refers to recorded original episodes. H&Y mean excludes missing values.')
        fig,ax=plt.subplots(figsize=(10,3.5));ax.bar(part.subjectID.astype(str),part.fog_seconds,color=[PALETTE[0] if x=='Development' else PALETTE[1] for x in part.partition]);ax.set(xlabel='Participant',ylabel='Retained FoG seconds')
        save_figure(root,fig,'F05_participant_burden','Retained FoG duration by participant; blue is development, orange is the fixed test partition. Duration is calculated from original retained samples, not overlapping-window sums.')
    return table

def configuration_report(root):
    X,y,ch,m=load_data(root);s=splits(root);rows=[]
    for fold in range(1,6):
        for cfg in CONFIGS:
            info=class_weights_for_fold(y,m,s,fold,cfg,'GYRO',X,ch)
            rows.append({'fold':fold,'configuration':cfg,**{k:v for k,v in info.items() if k!='training_subjects'}})
    t=pd.DataFrame(rows);save_table(root,t,'T05_training_class_weights','Actual configuration-specific training counts. ACC/GYRO/ACC+GYRO share labels and the common validity mask, so their ratios match. ODay duplicates both classes once for rotation; counts double but the ratio is unchanged.')
    definitions=pd.DataFrame({'Configuration':CONFIGS,'Meaning':['Left only','Right only','Both ankles as separate examples','One fixed random ankle per window','Reflect left, then pool','Pool, then random training reflection']})
    save_table(root,definitions,'T06_configurations','Verified reflection: ACC signs [1,1,-1], GYRO signs [-1,-1,1]. C5 applies the matching left-side transform at inference. Random C6 reflection is training-only.')
    fig,axes=plt.subplots(2,3,figsize=(11,4))
    for ax,r in zip(axes.flat,definitions.itertuples()):ax.axis('off');ax.text(.5,.65,r.Configuration,ha='center',fontsize=14,fontweight='bold',color=PALETTE[0]);ax.text(.5,.3,r.Meaning,ha='center',va='center',wrap=True)
    save_figure(root,fig,'F06_configurations','Definitions of the six ankle-training configurations. Each model input is one ankle, not a simultaneous bilateral sensor input.')
    return t

def architecture_report(root):
    descriptions=[('borzi_cnn','Published CNN; JSON reconstructed for current Keras','Mean-centered only','1 probability'),('oday_cnn','Authors\u2019 original CNN code','Per-window channel z-score','1 probability'),('tinierhar','Authors\u2019 original TinierHAR code','Training-fitted channel z-score','2 logits'),('tca','Published TCA via pinned whar-models','Training-fitted channel z-score','2 logits'),('causal_tcn','pytorch-tcn backbone + last-time-step linear head','Training-fitted channel z-score','2 logits'),('restep_cnn','Compact reference CNN designed for this study','Training-fitted channel z-score','1 logit')]
    table=pd.DataFrame(descriptions,columns=['Model','Implementation','Normalization','Output']);save_table(root,table,'T07_architectures','All architectures initialize from scratch and use the declared training-fold class-weighting policy. Imported architectures are not claimed as newly designed models.')
    fig,axes=plt.subplots(1,5,figsize=(12,2.5));labels=['Conv 16, k7\nBN + ReLU\nPool 2','Conv 32, k5\nBN + ReLU\nPool 2','Conv 64, k3\nBN + ReLU','Global average\npooling\nDropout 0.3','Linear 64 to 1\nFoG logit']
    for ax,label in zip(axes,labels):ax.axis('off');ax.text(.5,.5,label,ha='center',va='center',bbox={'boxstyle':'round,pad=.7','facecolor':'#e9f3f6','edgecolor':PALETTE[0]})
    for left,right in zip(axes[:-1],axes[1:]):
        left.annotate('',xy=(.01,.5),xycoords=right.transAxes,xytext=(.99,.5),textcoords=left.transAxes,arrowprops={'arrowstyle':'->','color':PALETTE[0]})
    save_figure(root,fig,'F07_reference_cnn','Study reference CNN for 120-sample, 3- or 6-channel inputs. Trainable parameters: 9,329 (3 channels), 9,665 (6 channels); counts exclude BatchNorm running-statistic buffers.')
    return table

def training_report(root):
    root=Path(root);rows=[]
    for infofile in sorted((root/'runs').glob('*/*/*/fold_*/seed_42/run_info.json')):
        if not (infofile.parent/'COMPLETE.json').exists():continue
        info=json.loads(infofile.read_text());rows.append({k:info[k] for k in ['model','configuration','modality','fold','best_epoch','epochs_run','best_validation_loss']})
    if not rows:raise FileNotFoundError('No completed main training runs; no performance figure will be fabricated.')
    table=pd.DataFrame(rows);save_table(root,table,'T08_training_summary','Completed weighted main runs only; validation participants select checkpoints.')
    fig,axes=plt.subplots(2,3,figsize=(11,6))
    for ax,name in zip(axes.flat,MODELS):
        path=root/'runs'/name/'C5'/'GYRO'/'fold_1'/'seed_42'/'history.csv'
        if path.exists():
            h=pd.read_csv(path);ax.plot(h.epoch,h.train_loss,label='Weighted training');ax.plot(h.epoch,h.val_loss,label='Unweighted validation');ax.legend(fontsize=7)
        ax.set(title=name,xlabel='Epoch',ylabel='Loss')
    save_figure(root,fig,'F08_learning_curves','Representative C5/GYRO/fold-1 training histories. Weighted training and unweighted validation are different objectives, so their absolute gap is not itself an overfitting estimate.')
    return table

def development_report(root):
    root=Path(root);s=pd.read_csv(root/'results/development/singles.csv');save_table(root,s,'T09_development_singles','Systems ranked only by pooled development average precision. Left/right average precision are supporting breakdowns; these are selection-set results.')
    fig,axes=plt.subplots(2,3,figsize=(12,7));lo,hi=float(s.auprc.min()),float(s.auprc.max())
    for ax,name in zip(axes.flat,MODELS):
        t=s[s.members==name].pivot(index='configuration',columns='modality',values='auprc').reindex(index=CONFIGS,columns=MODALITIES);im=ax.imshow(t.to_numpy(),vmin=lo,vmax=hi,cmap='YlGnBu',aspect='auto')
        ax.set(title=name,xticks=range(3),xticklabels=MODALITIES,yticks=range(6),yticklabels=CONFIGS)
        for i in range(6):
            for j in range(3):ax.text(j,i,f'{t.iloc[i,j]:.3f}',ha='center',va='center',fontsize=8)
    fig.colorbar(im,ax=list(axes.flat),label='Development average precision',shrink=.7)
    save_figure(root,fig,'F09_development_heatmaps','Full 6-configuration by 3-modality grid for each architecture; all values computed from participant-held-out development probabilities.')
    transfer=s[s.configuration.isin(['C1','C2'])][['members','configuration','modality','auprc_L','auprc_R']];save_table(root,transfer,'T10_cross_limb','C1 trains on left only and C2 on right only; both evaluation ankles belong to outer-held-out participants.')
    top=s[s.configuration.isin(['C3','C4','C5','C6'])].head(10);fig,ax=plt.subplots(figsize=(9,4));xx=np.arange(len(top));ax.scatter(xx,top.auprc_L,label='Left',color=PALETTE[0]);ax.scatter(xx,top.auprc_R,label='Right',color=PALETTE[1]);ax.vlines(xx,np.minimum(top.auprc_L,top.auprc_R),np.maximum(top.auprc_L,top.auprc_R),color='gray',alpha=.5);ax.set(xticks=xx,xticklabels=top.system_id,ylabel='Development average precision');ax.tick_params(axis='x',rotation=60,labelsize=7);ax.legend()
    save_figure(root,fig,'F09b_development_ankles','Left/right average precision for ten leading eligible single-model settings, ordered by pooled development AUPRC. No worst-ankle or gap criterion changes the ranking.')
    return s

def ensemble_report(root):
    t=pd.read_csv(Path(root)/'results/development/ensembles.csv');save_table(root,t.head(25),'T11_ensembles','Leading development ensembles; pair/triple sizes are explicit. Triples are supplementary and ineligible as primary.')
    top=t[t.n_members==2].head(15);fig,ax=plt.subplots(figsize=(9,5));ax.barh(top.system_id,top.gain_over_best_member,color=PALETTE[0]);ax.axvline(0,color='black',lw=.7);ax.set_xlabel('AUPRC difference versus strongest constituent');ax.invert_yaxis();ax.tick_params(axis='y',labelsize=7)
    save_figure(root,fig,'F10_ensemble_gain','Development AUPRC gain or loss of leading pairs relative to their strongest constituent; no test-based ensemble selection.')
    return t

def threshold_report(root):
    root=Path(root);t=pd.read_csv(root/'results/development/thresholds.csv');save_table(root,t,'T12_threshold_analysis','Cross-fitted development threshold metrics: each prediction fold uses a cutoff fitted on the other prediction folds. Final cutoffs fit all OOF predictions. This is not a fully nested independent estimate of the complete selection procedure.')
    lock=json.loads((root/'config/finalists.json').read_text());primary=next(x for x in lock['systems'] if x['system_id']==lock['primary_system_id']);f=pd.read_csv(root/primary['prediction_file'])
    fig,axes=plt.subplots(1,2,figsize=(10,4));pr,re,th=precision_recall_curve(f.true_label,f.probability);fpr,tpr,_=roc_curve(f.true_label,f.probability)
    axes[0].plot(re,pr,color=PALETTE[0]);axes[0].axhline(f.true_label.mean(),ls='--',color='gray',label='Positive prevalence');axes[0].set(xlabel='Recall',ylabel='Precision',title='Primary system: development PR')
    axes[1].plot(fpr,tpr,color=PALETTE[0]);axes[1].plot([0,1],[0,1],ls='--',color='gray');axes[1].set(xlabel='False-positive rate',ylabel='Sensitivity',title='Primary system: development ROC')
    from .evaluation import metrics
    for i,(rule,cut) in enumerate(primary['thresholds'].items()):
        m=metrics(f.true_label,f.probability,cut);axes[0].scatter(m['sensitivity'],m['precision'],label=rule,color=PALETTE[i+1]);axes[1].scatter(1-m['specificity'],m['sensitivity'],label=rule,color=PALETTE[i+1])
    for ax in axes:ax.legend(fontsize=8)
    save_figure(root,fig,'F11_development_operating_points','Primary finalist development curves. Markers show policies fitted on all OOF predictions and are descriptive in-sample operating points; T12 supplies the cross-fitted development threshold metrics. EER remains primary.')
    fig,ax=plt.subplots(figsize=(8,4));grid=np.linspace(0,1,201)
    for measure in ['precision','sensitivity','f1']:ax.plot(grid,[metrics(f.true_label,f.probability,x)[measure] for x in grid],label=measure)
    ax.set(xlabel='Probability threshold',ylabel='Metric');ax.legend();save_figure(root,fig,'F12_threshold_tradeoffs','Primary finalist development threshold trade-offs. This plot does not select the primary threshold strategy; EER was fixed in advance.')
    return t

def test_report(root):
    root=Path(root);t=pd.read_csv(root/'results/test/overall.csv');save_table(root,t[t.strategy=='eer'],'T13_test_primary_EER','Previously examined six-participant FoG-STAR hold-out; frozen development-derived EER policies. No external evaluation in this stage.')
    save_table(root,t[t.strategy!='eer'],'T14_test_supplementary_thresholds','Supplementary Max-F1/G-Mean strategies fixed using development data, not optimized on these test participants.')
    sides=pd.read_csv(root/'results/test/per_side.csv');save_table(root,sides,'T15_test_ankles','Separate left/right test metrics. Do not interpret a small ankle gap alone as strong performance.')
    ci=pd.read_csv(root/'results/test/confidence_intervals.csv');save_table(root,ci,'T16_test_confidence_intervals','Participant-bootstrap percentile 95% intervals, both ankles resampled together. Replicates lacking either class are excluded from ranking-metric intervals.')
    lock=json.loads((root/'config/finalists.json').read_text());primary=lock['primary_system_id'];r=t[(t.system_id==primary)&(t.strategy=='eer')].iloc[0]
    fig,ax=plt.subplots(figsize=(4,4));matrix=np.array([[r.tn,r.fp],[r.fn,r.tp]],int);ax.imshow(matrix,cmap='Blues')
    for i in range(2):
        for j in range(2):ax.text(j,i,str(matrix[i,j]),ha='center',va='center',fontsize=14)
    ax.set(xticks=[0,1],xticklabels=['Non-FoG','FoG'],yticks=[0,1],yticklabels=['Non-FoG','FoG'],xlabel='Predicted',ylabel='True')
    save_figure(root,fig,'F13_test_confusion_matrix','Primary system at its fixed EER threshold; both ankles pooled for scoring. Counts are windows, not independent episodes or participants.')
    wide=sides[sides.strategy=='eer'].pivot(index='system_id',columns='side',values='auprc');fig,ax=plt.subplots(figsize=(9,4));xx=np.arange(len(wide));ax.scatter(xx,wide.L,label='Left',color=PALETTE[0]);ax.scatter(xx,wide.R,label='Right',color=PALETTE[1]);ax.vlines(xx,wide.min(axis=1),wide.max(axis=1),color='gray',alpha=.5);ax.set(xticks=xx,xticklabels=wide.index,ylabel='Test average precision');ax.tick_params(axis='x',rotation=60,labelsize=7);ax.legend()
    save_figure(root,fig,'F14_test_ankle_comparison','Frozen finalists\u2019 left/right AUPRC on the six held-out participants; these values are not used to reselect a system.')
    frame=pd.read_csv(root/'results/test'/f'{canonical_hash(primary)[:16]}_probabilities.csv');fig,axes=plt.subplots(1,2,figsize=(9,4));pr,re,_=precision_recall_curve(frame.true_label,frame.probability);fpr,tpr,_=roc_curve(frame.true_label,frame.probability)
    axes[0].plot(re,pr,color=PALETTE[0]);axes[0].axhline(frame.true_label.mean(),color='gray',ls='--');axes[0].set(xlabel='Recall',ylabel='Precision',title='Primary system: held-out PR')
    axes[1].plot(fpr,tpr,color=PALETTE[0]);axes[1].plot([0,1],[0,1],color='gray',ls='--');axes[1].set(xlabel='False-positive rate',ylabel='Sensitivity',title='Primary system: held-out ROC')
    save_figure(root,fig,'F15_test_curves','Primary system held-out PR and ROC curves; descriptive test results only, not used to adjust architecture, loss or threshold.')
    return t

def export_index(root):
    root=Path(root);rows=[]
    for category in ['figures','tables']:
        for path in sorted((root/'.local/report'/category).glob('*.caption.txt')):
            rows.append({'category':category,'name':path.name.replace('.caption.txt',''),'caption':path.read_text().strip()})
    t=pd.DataFrame(rows);t.to_csv(root/'.local/report/index.csv',index=False);return t
