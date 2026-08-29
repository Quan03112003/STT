import sys,subprocess
from pathlib import Path
wheel=next(Path('/kaggle/input').rglob('bitsandbytes-0.50.1-*.whl'))
subprocess.run([sys.executable,'-m','pip','install','--no-deps','-q',str(wheel)],check=True)
import json,hashlib,math,random,re,time,platform,gc,importlib.metadata as md
import torch,transformers,peft,bitsandbytes
from datasets import Dataset
from peft import LoraConfig,prepare_model_for_kbit_training,PeftModel
from transformers import AutoTokenizer,AutoModelForCausalLM,BitsAndBytesConfig,Trainer,TrainingArguments,TrainerCallback

SEED=42; MODEL_ID='Qwen/Qwen2.5-7B-Instruct'; MODEL=str(next(p.parent for p in Path('/kaggle/input').rglob('config.json') if 'qwen' in str(p).casefold())); MAXLEN=2048; OUT=Path('/kaggle/working/curator_stage1_smoke'); OUT.mkdir(parents=True,exist_ok=True)
DATA=next(p.parent for p in Path('/kaggle/input').rglob('train_sft.jsonl'))
EXPECTED={'train_sft.jsonl':'3c35ec273cad5ffe3e50930c4cfe1028e8b0236494c8b61cd8d7f8bbc08cefe1','dev_sft.jsonl':'a4044030ce79a6226f41fd1678674fb752ee339e8dcb514e6822e83c0fe315f8','manifest.json':'0bcf6d53e80e2a926a538c45957bdf280dcc992af88ef6674dae5b30b5d75257'}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def edit(a,b):
 d=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  n=[i]+[0]*len(b)
  for j,y in enumerate(b,1): n[j]=min(n[j-1]+1,d[j]+1,d[j-1]+(x!=y))
  d=n
 return d[-1]
def wer(refs,hyps): return sum(edit(r.split(),h.split()) for r,h in zip(refs,hyps))/max(1,sum(len(r.split()) for r in refs))
def cer(refs,hyps): return sum(edit(list(r),list(h)) for r,h in zip(refs,hyps))/max(1,sum(len(r) for r in refs))
actual={k:sha(DATA/k) for k in EXPECTED}; assert actual==EXPECTED,(actual,EXPECTED)
def rows(p): return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
train_rows,dev_rows=rows(DATA/'train_sft.jsonl'),rows(DATA/'dev_sft.jsonl')
gpu=torch.cuda.get_device_name(0); props=torch.cuda.get_device_properties(0); bf16=torch.cuda.is_bf16_supported(); dtype=torch.bfloat16 if bf16 else torch.float16
env={'GPU':gpu,'VRAM_GB':props.total_memory/2**30,'CUDA':torch.version.cuda,'PyTorch':torch.__version__,'Transformers':transformers.__version__,'PEFT':peft.__version__,'TRL':md.version('trl') if any(d.metadata['Name']=='trl' for d in md.distributions()) else 'not installed/not used','bitsandbytes':bitsandbytes.__version__,'compute_dtype':str(dtype)}; print(json.dumps(env,indent=2))
tok=AutoTokenizer.from_pretrained(MODEL); tok.pad_token=tok.eos_token; tok.padding_side='right'
def ids(msgs,gen=False):
 result=tok.apply_chat_template(msgs,tokenize=True,add_generation_prompt=gen)
 if hasattr(result,'ids'): return result.ids
 if isinstance(result,dict): return result['input_ids']
 return list(result)
def encode(r):
 rendered=tok.apply_chat_template(r['messages'],tokenize=False,add_generation_prompt=False)
 target=r['messages'][-1]['content']; target_start=rendered.rfind(target); assert target and target_start>=0
 encoded=tok(rendered,add_special_tokens=False,return_offsets_mapping=True)
 full=encoded['input_ids']; target_end=target_start+len(target)
 labels=[token if end>target_start and start<target_end else -100 for token,(start,end) in zip(full,encoded['offset_mapping'])]
 assert len(full)<=MAXLEN
 assert any(token!=-100 for token in labels)
 return {'input_ids':full,'attention_mask':[1]*len(full),'labels':labels,'sample_id':r['sample_id'],'source_type':r['source_type']}
encoded_train=[encode(r) for r in train_rows]; encoded_dev=[encode(r) for r in dev_rows]
longest=max(encoded_train+encoded_dev,key=lambda x:len(x['input_ids']))
rng=random.Random(SEED); ws=[x for x in encoded_train if x['source_type']=='workshop']; ps=[x for x in encoded_train if x['source_type']=='public']; checked=rng.sample(ws,3)+rng.sample(ps,3)+[longest]
mask_report=[]
for x in checked:
 supervised=sum(v!=-100 for v in x['labels']); first=next(i for i,v in enumerate(x['labels']) if v!=-100); assert supervised>0 and all(v==-100 for v in x['labels'][:first])
 mask_report.append({'sample_id':x['sample_id'],'total_tokens':len(x['input_ids']),'masked_tokens':first,'supervised_tokens':supervised,'assistant_start':first})
(OUT/'masking_report.json').write_text(json.dumps(mask_report,ensure_ascii=False,indent=2))
def collate(items):
 n=max(len(x['input_ids']) for x in items); result={}
 result['input_ids']=torch.tensor([x['input_ids']+[tok.pad_token_id]*(n-len(x['input_ids'])) for x in items]); result['attention_mask']=torch.tensor([x['attention_mask']+[0]*(n-len(x['attention_mask'])) for x in items]); result['labels']=torch.tensor([x['labels']+[-100]*(n-len(x['labels'])) for x in items]); return result
def stable(rows_,source,n): return sorted([r for r in rows_ if r['source_type']==source],key=lambda r:hashlib.sha256(f'{SEED}:{r["sample_id"]}'.encode()).hexdigest())[:n]
eval_rows=stable(dev_rows,'workshop',10)+stable(dev_rows,'public',10); (OUT/'smoke_eval_ids.json').write_text(json.dumps([r['sample_id'] for r in eval_rows],indent=2))
bnb=BitsAndBytesConfig(load_in_4bit=True,bnb_4bit_quant_type='nf4',bnb_4bit_use_double_quant=True,bnb_4bit_compute_dtype=dtype)
model=AutoModelForCausalLM.from_pretrained(MODEL,quantization_config=bnb,device_map='auto',torch_dtype=dtype); base_revision=getattr(model.config,'_commit_hash',None); model.config.use_cache=False
def extract_gold(r): return r['messages'][-1]['content']
def raw_prompt(r): return r['messages'][-2]['content']
@torch.inference_mode()
def generate(m,r):
 prompt=ids(r['messages'][:-1],True); inp=torch.tensor([prompt],device=m.device); out=m.generate(inp,max_new_tokens=768,do_sample=False,pad_token_id=tok.eos_token_id); return tok.decode(out[0,len(prompt):],skip_special_tokens=True).strip()
def parse(s):
 try:
  obj=json.loads(s); seg=obj['segments']; return obj,seg
 except Exception:return None,[]
def text_from(s): return ' '.join(str(x.get('text','')) for x in parse(s)[1]).strip()
def metric(records,key):
 groups={};
 for name,subset in [('ALL',records),('WORKSHOP',[x for x in records if x['source']=='workshop']),('PUBLIC',[x for x in records if x['source']=='public'])]:
  valid=idsok=0; refs=[]; hyps=[]; raws=[]; over=0
  for x in subset:
   g=parse(x['gold'])[1]; p=parse(x[key])[1]; valid+=bool(p); idsok+=[z.get('id') for z in p]==[z.get('id') for z in g]; ref=' '.join(z['text'] for z in g); hyp=' '.join(z.get('text','') for z in p); raw=re.sub(r'^===.*?===\n','',x['input'],flags=re.S); refs.append(ref);hyps.append(hyp);raws.append(raw); over+=bool(p) and re.sub(r'\W','',hyp.casefold())!=re.sub(r'\W','',ref.casefold()) and wer(ref,raw)<.15
  groups[name]={'count':len(subset),'valid_json_rate':valid/max(1,len(subset)),'id_preservation_rate':idsok/max(1,len(subset)),'WER':wer(refs,hyps),'CER':cer(refs,hyps),'raw_WER':wer(refs,raws),'WER_improvement_vs_raw':wer(refs,raws)-wer(refs,hyps),'identity_light_overcorrection':over}
 return groups
base_records=[]; t=time.time()
for r in eval_rows: base_records.append({'sample_id':r['sample_id'],'source':r['source_type'],'input':raw_prompt(r),'gold':extract_gold(r),'base_output':generate(model,r)})
base_eval_s=time.time()-t; Path(OUT/'smoke_base_outputs.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in base_records)); base_metrics=metric(base_records,'base_output'); (OUT/'smoke_base_metrics.json').write_text(json.dumps(base_metrics,indent=2))
model=prepare_model_for_kbit_training(model,use_gradient_checkpointing=True); model=peft.get_peft_model(model,LoraConfig(r=16,lora_alpha=32,lora_dropout=.05,target_modules=['q_proj','k_proj','v_proj','o_proj'],bias='none',task_type='CAUSAL_LM')); trainable=sum(p.numel() for p in model.parameters() if p.requires_grad); total=sum(p.numel() for p in model.parameters()); model.print_trainable_parameters()
history=[]
class Log(TrainerCallback):
 def on_log(self,args,state,control,logs=None,**kw):
  if logs: history.append({'step':state.global_step,**logs,'gpu_allocated_gb':torch.cuda.max_memory_allocated()/2**30,'gpu_reserved_gb':torch.cuda.max_memory_reserved()/2**30})
args=TrainingArguments(output_dir=str(OUT/'checkpoints'),max_steps=50,per_device_train_batch_size=1,gradient_accumulation_steps=16,gradient_checkpointing=True,learning_rate=1e-4,warmup_ratio=.03,lr_scheduler_type='cosine',weight_decay=.01,optim='paged_adamw_8bit',max_grad_norm=1.0,logging_steps=1,save_strategy='no',report_to='none',seed=SEED,data_seed=SEED,bf16=bf16,fp16=not bf16,remove_unused_columns=False)
trainer=Trainer(model=model,args=args,train_dataset=Dataset.from_list([{k:v for k,v in x.items() if k in ('input_ids','attention_mask','labels')} for x in encoded_train]),data_collator=collate,callbacks=[Log()]); start=time.time(); result=trainer.train(); train_s=time.time()-start; assert trainer.state.global_step==50
adapter=OUT/'adapter'; model.save_pretrained(adapter,safe_serialization=True); tok.save_pretrained(adapter); trainer.state.save_to_json(str(OUT/'trainer_state.json')); (OUT/'loss_history.json').write_text(json.dumps(history,indent=2))
config={'SMOKE_ONLY':True,'base_model':MODEL_ID,'resolved_model_path':MODEL,'base_revision':base_revision,'max_seq_length':2048,'max_steps':50,'r':16,'alpha':32,'dropout':.05,'targets':['q_proj','k_proj','v_proj','o_proj'],'batch_size':1,'gradient_accumulation':16,'learning_rate':1e-4,'warmup_ratio':.03,'scheduler':'cosine','weight_decay':.01,'compute_dtype':str(dtype),'dataset_hashes':actual}; (OUT/'training_config.json').write_text(json.dumps(config,indent=2))
del trainer,model; gc.collect(); torch.cuda.empty_cache(); reload_base=AutoModelForCausalLM.from_pretrained(MODEL,quantization_config=bnb,device_map='auto',torch_dtype=dtype); reloaded=PeftModel.from_pretrained(reload_base,adapter); reloaded.eval(); smoke_records=[]; t=time.time()
for b,r in zip(base_records,eval_rows): smoke_records.append({**b,'raw_transcript':raw_prompt(r),'smoke_output':generate(reloaded,r)})
smoke_eval_s=time.time()-t; Path(OUT/'smoke_finetuned_outputs.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in smoke_records)); smoke_metrics=metric(smoke_records,'smoke_output'); (OUT/'smoke_finetuned_metrics.json').write_text(json.dumps(smoke_metrics,indent=2))
qual=smoke_records[:7]+[x for x in smoke_records if x['source']=='public'][:3]; (OUT/'qualitative_examples.json').write_text(json.dumps(qual,ensure_ascii=False,indent=2))
losses=[x['loss'] for x in history if 'loss'in x]; report={'SMOKE_PASS':bool(losses) and all(math.isfinite(x) for x in losses),'FULL_TRAINING_STARTED':False,'environment':env,'dataset_hashes':actual,'train_examples':len(train_rows),'dev_examples':len(dev_rows),'masking':{'checked':len(checked),'failures':0,'target_truncation':0,'longest_tokens':len(longest['input_ids']),'longest_supervised':sum(x!=-100 for x in longest['labels'])},'qlora':{**config,'trainable_params':trainable,'total_params':total,'trainable_percent':100*trainable/total},'training':{'steps':50,'initial_loss':losses[0],'final_loss':losses[-1],'min_loss':min(losses),'runtime_seconds':train_s,'peak_allocated_gb':torch.cuda.max_memory_allocated()/2**30,'peak_reserved_gb':torch.cuda.max_memory_reserved()/2**30},'baseline_metrics':base_metrics,'smoke_metrics':smoke_metrics,'evaluation_runtime_seconds':base_eval_s+smoke_eval_s}; (OUT/'smoke_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
hashes={str(p.relative_to(OUT)):sha(p) for p in [adapter/'adapter_model.safetensors',adapter/'adapter_config.json',OUT/'training_config.json',OUT/'smoke_report.json']}; (OUT/'smoke_hashes.json').write_text(json.dumps(hashes,indent=2)); print(json.dumps(report,indent=2))
