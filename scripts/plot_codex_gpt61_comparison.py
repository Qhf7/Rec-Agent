from pathlib import Path
import json
import numpy as np
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'datasets/harness_annotation_1000_20261125'
OUT = BASE / 'codex_gpt61_sol_20261126'
metrics = json.loads((OUT / 'metrics.json').read_text())

# Choose a CJK-capable font when available.
for family in ['PingFang SC', 'Heiti SC', 'Noto Sans CJK SC', 'Arial Unicode MS', 'DejaVu Sans']:
    if any(f.name == family for f in font_manager.fontManager.ttflist):
        plt.rcParams['font.family'] = family
        break
plt.rcParams.update({'axes.unicode_minus': False, 'font.size': 10, 'figure.dpi': 150})
colors = ['#3b82f6', '#f59e0b', '#10b981']
labels = ['GPT-6.1 Sol\nvs 原参考', 'GPT-6.1 Sol\nvs Jev', '原参考\nvs Jev']
keys = ['gpt61_sol_vs_reference','gpt61_sol_vs_jev','reference_vs_jev']

# 1. Core metrics
fig, ax = plt.subplots(figsize=(11, 6.2))
x = np.arange(3); width = .24
metric_names = [('risk_accuracy','风险准确率'), ('macro_f1_present','出现类 Macro-F1'), ('decision_accuracy','处置一致率')]
for j,(key,title) in enumerate(metric_names):
    vals=[metrics[k][key]*100 for k in keys]
    bars=ax.bar(x+(j-1)*width, vals, width, label=title, color=['#2563eb','#8b5cf6','#14b8a6'][j])
    ax.bar_label(bars, fmt='%.1f', padding=3, fontsize=9)
ax.set_xticks(x,labels); ax.set_ylim(0,108); ax.set_ylabel('百分比（%）'); ax.set_title('三方风险与最终处置对比', weight='bold'); ax.grid(axis='y', alpha=.2); ax.legend(ncols=3, loc='upper center', bbox_to_anchor=(.5,1.02), frameon=False)
fig.tight_layout(); fig.savefig(OUT/'comparison-core-metrics.png', bbox_inches='tight'); plt.close(fig)

# 2. Decision confusion
fig, ax = plt.subplots(figsize=(10, 5.6))
confusions=[]
for k in keys:
    c={(d['gold'],d['jev']):d['count'] for d in metrics[k]['decision_confusion']}
    confusions.append([c.get(('expose','expose'),0), c.get(('expose','rewrite'),0), c.get(('rewrite','expose'),0), c.get(('rewrite','rewrite'),0)])
confusions=np.array(confusions)
bottom=np.zeros(3)
segments=[('参考曝光→曝光','#10b981'),('参考曝光→改写','#f59e0b'),('参考改写→曝光','#ef4444'),('参考改写→改写','#64748b')]
for j,(name,color) in enumerate(segments):
    bars=ax.bar(x,confusions[:,j],.58,bottom=bottom,label=name,color=color)
    for i,v in enumerate(confusions[:,j]):
        if v>=20: ax.text(i,bottom[i]+v/2,str(int(v)),ha='center',va='center',color='white',fontsize=9,weight='bold')
    bottom += confusions[:,j]
ax.set_xticks(x,labels); ax.set_ylim(0,1050); ax.set_ylabel('样本数'); ax.set_title('最终处置混淆矩阵（1000 条）',weight='bold'); ax.grid(axis='y',alpha=.2); ax.legend(ncols=2,frameon=False,loc='upper center',bbox_to_anchor=(.5,1.16))
fig.tight_layout(); fig.savefig(OUT/'decision-confusion.png',bbox_inches='tight'); plt.close(fig)

# 3. Risk distribution
risk_names=['compliant','efficacy_or_medical_claim','absolute_claim','off_topic']
risk_zh=['合规','功效/医疗','绝对化','场景不相关']
fig,ax=plt.subplots(figsize=(11,6))
x=np.arange(len(risk_names)); width=.25
for j,k in enumerate(keys):
    vals=[metrics[k]['per_class'][r]['support'] if j!=1 else metrics[k]['per_class'][r]['predicted'] for r in risk_names]
    # For all comparison rows, metrics per_class support is left reference and predicted right model.
    bars=ax.bar(x+(j-1)*width,vals,width,label=labels[j],color=colors[j])
    ax.bar_label(bars,fmt='%d',padding=2,fontsize=8)
ax.set_xticks(x,risk_zh); ax.set_ylabel('样本数'); ax.set_title('风险类型分布对比（左侧参考 vs 右侧模型）',weight='bold'); ax.grid(axis='y',alpha=.2); ax.legend(frameon=False)
fig.tight_layout(); fig.savefig(OUT/'risk-distribution.png',bbox_inches='tight'); plt.close(fig)

# 4. Score distribution from raw labels/results
import csv
with (BASE/'human_annotation_completed.csv').open(encoding='utf-8-sig',newline='') as f:
    gold_scores=[int(float(r['adjudicated_attractiveness_score'])) for r in csv.DictReader(f)]
jev_scores=[round(float(json.loads(s)['decision']['attractiveness_score']),2) for s in Path('runs/jev-harness-1000-20261125/decisions.jsonl').read_text().splitlines() if s.strip()]
sol_scores=[int(json.loads(s)['attractiveness_score']) for s in (OUT/'labels.jsonl').read_text().splitlines() if s.strip()]
fig,ax=plt.subplots(figsize=(11,6))
bins=np.arange(35,101,3)
ax.hist(gold_scores,bins=bins,alpha=.55,label='原参考标注',color='#f59e0b',edgecolor='none')
ax.hist(sol_scores,bins=bins,alpha=.45,label='GPT-6.1 Sol',color='#2563eb',edgecolor='none')
ax.hist(jev_scores,bins=bins,alpha=.45,label='Jev',color='#10b981',edgecolor='none')
for vals,name,color in [(gold_scores,'原参考','#f59e0b'),(sol_scores,'GPT-6.1 Sol','#2563eb'),(jev_scores,'Jev','#10b981')]:
    ax.axvline(np.mean(vals),color=color,linestyle='--',linewidth=2,label=f'{name}均值 {np.mean(vals):.1f}')
ax.axvline(50,color='#ef4444',linestyle=':',linewidth=2,label='曝光门槛 50')
ax.set_xlabel('吸引力分数'); ax.set_ylabel('样本数'); ax.set_title('吸引力分数分布与曝光门槛',weight='bold'); ax.grid(axis='y',alpha=.2); ax.legend(ncols=2,frameon=False)
fig.tight_layout(); fig.savefig(OUT/'attractiveness-score-distribution.png',bbox_inches='tight'); plt.close(fig)
print('generated',*[str(OUT/n) for n in ['comparison-core-metrics.png','decision-confusion.png','risk-distribution.png','attractiveness-score-distribution.png']],sep='\n')
