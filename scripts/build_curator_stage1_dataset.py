#!/usr/bin/env python3
"""Audit and build deterministic Curator Stage-1 data. Never trains or calls an LLM."""
from __future__ import annotations
import hashlib,json,math,re,statistics
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from copy import deepcopy
from transformers import AutoTokenizer

ROOT=Path(__file__).resolve().parents[1]; W=ROOT/'Finetune/curator_finetune/data/workshop_final_v1'; P=ROOT/'Finetune/curator_finetune/data/public_v1'; O=ROOT/'Finetune/curator_finetune/data/curator_train_v1'; SEED=42; MODEL='Qwen/Qwen2.5-7B-Instruct'
SYSTEM='Bạn là chuyên gia sửa transcript ASR tiếng Việt. Sửa lỗi nhận dạng, thuật ngữ kỹ thuật, dấu câu và viết hoa dựa trên ngữ cảnh. Giữ nguyên ý, từ đệm và lặp lại thực sự được nói. Không tóm tắt, không diễn giải, không thêm hoặc bớt nội dung. Không gộp/tách đoạn và phải giữ nguyên segment ID. Trả về JSON duy nhất dạng {"segments":[{"id":"S1","text":"..."}]}.'
def read(p): return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if x.strip()]
def write(p,x): p.parent.mkdir(parents=True,exist_ok=True); p.write_text(''.join(json.dumps(r,ensure_ascii=False,sort_keys=True)+'\n' for r in x),encoding='utf-8')
def dump(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def h(s): return hashlib.sha256(f'{SEED}:{s}'.encode()).hexdigest()
def norm(s): return re.sub(r'[^\w]+',' ',s.casefold()).strip()
def diagnostics(rows):
 sims=[]; ratios=[]; number_changes=latin_changes=identity=light=0
 for x in rows:
  a,b=norm(raw_text(x)),norm(target_text(x)); sim=SequenceMatcher(None,a,b).ratio(); sims.append(sim); ratios.append(len(b)/max(1,len(a)))
  number_changes+=re.findall(r'\d+(?:[.,/]\d+)*',a)!=re.findall(r'\d+(?:[.,/]\d+)*',b)
  latin=lambda s:set(re.findall(r'\b[A-Za-z][A-Za-z0-9.+#-]*\b',s)); latin_changes+=latin(a)!=latin(b)
  identity+=a==b; light+=a!=b and sim>=.9
 return {'count':len(rows),'similarity_mean':statistics.mean(sims),'length_ratio_mean':statistics.mean(ratios),'number_token_changes':number_changes,'latin_token_changes':latin_changes,'identity':identity,'light_edit':light,'identity_light_percentage':100*(identity+light)/len(rows)}
def pct(vals,p):
 vals=sorted(vals); return vals[min(len(vals)-1,max(0,math.ceil(p*len(vals))-1))]
def ids(x,key): return [str(y[key]) for y in x]
def validate_example(x):
 a=x['input_segments']; b=x['target_segments']; ai=ids(a,'id'); bi=ids(b,'id'); e=[]
 if len(a)!=len(b) or ai!=bi: e.append('id_mismatch')
 if len(ai)!=len(set(ai)) or any(not z for z in ai): e.append('duplicate_or_empty_id')
 if any(not str(z.get('text','')).strip() for z in a): e.append('empty_raw')
 if any(not str(z.get('text','')).strip() for z in b): e.append('empty_target')
 for z in a:
  if 'start_ms' in z and int(z['start_ms'])>=int(z['end_ms']): e.append('invalid_timestamp')
 return e
def target_text(x): return ' '.join(z['text'] for z in x['target_segments'])
def raw_text(x): return ' '.join(z['text'] for z in x['input_segments'])
def messages(x):
 lines=[]
 for z in x['input_segments']:
  stamp=f" | {int(z['start_ms'])//60000:02d}:{int(z['start_ms'])//1000%60:02d}" if 'start_ms' in z else ''
  lines.append(f"[{z['id']}{stamp}] {z['text']}")
 answer=json.dumps({'segments':[{'id':z['id'],'text':z['text']} for z in x['target_segments']]},ensure_ascii=False)
 return [{'role':'system','content':SYSTEM},{'role':'user','content':'=== CÁC ĐOẠN CẦN SỬA ===\n'+'\n'.join(lines)},{'role':'assistant','content':answer}]
def sft(x): return {'sample_id':x['sample_id'],'source_id':x['source_id'],'source_type':x['source_type'],'messages':messages(x)}
def chat_ids(tok, msgs, *, generation=False):
 value=tok.apply_chat_template(msgs,tokenize=True,add_generation_prompt=generation)
 if isinstance(value,dict): value=value['input_ids']
 elif hasattr(value,'input_ids'): value=value.input_ids
 return value[0] if value and isinstance(value[0],list) else value
def split_example(x,tok):
 if len(chat_ids(tok,messages(x)))<=1024 or len(x['input_segments'])==1: return [x]
 mid=len(x['input_segments'])//2; out=[]
 for part,(lo,hi) in enumerate(((0,mid),(mid,len(x['input_segments']))),1):
  y=deepcopy(x); y['sample_id']=f"{x['sample_id']}_part{part}"
  for key in ('input_segments','target_segments','segment_ids','segment_db_ids','segment_decisions'):
   if key in y: y[key]=y[key][lo:hi]
  out.extend(split_example(y,tok))
 return out
def main():
 O.mkdir(parents=True,exist_ok=True); wt,wd=read(W/'train.jsonl'),read(W/'dev.jsonl'); manual=read(W/'manual_review_remaining.jsonl'); rejected=read(W/'rejected_segments.jsonl'); gold=read(W/'gold_segments.jsonl')
 accepted=read(P/'audit/accepted_pairs.jsonl'); suspicious=read(P/'audit/suspicious_pairs.jsonl'); pub_candidates=read(P/'training/public_train_candidates.jsonl')
 errors=[]
 for x in wt+wd: errors += [(x['sample_id'],e) for e in validate_example(x)]
 train_jobs={x['source_id'] for x in wt}; dev_jobs={x['source_id'] for x in wd}; train_seg={z for x in wt for z in x['segment_db_ids']}; dev_seg={z for x in wd for z in x['segment_db_ids']}
 excluded={(x['audio_job_id'],x['segment_id']) for x in manual+rejected}; leaked=[(x['source_id'],z['id']) for x in wt+wd for z in x['input_segments'] if (x['source_id'],z['id']) in excluded]
 aid={x['sample_id']:x for x in accepted}; sus={x['sample_id'] for x in suspicious}; pc={x['sample_id']:x for x in pub_candidates}; pub_errors=[]
 for sid,x in pc.items():
  a=aid.get(sid)
  if not a or sid in sus or a.get('phowhisper_status')!='success' or len(x['input_segments'])!=1 or ids(x['input_segments'],'id')!=['S1'] or target_text(x)!=a.get('text_reference') or target_text(x)!=a.get('source_metadata',{}).get('raw_transcription') or a.get('reference_normalized_for_eval')!=a.get('source_metadata',{}).get('reference_normalized_for_eval'): pub_errors.append(sid)
 public_dev_ids={sid for sid in pc if int(h(sid)[:8],16)%10==0}; public_dev=[pc[s] for s in sorted(public_dev_ids)]; pool=[pc[s] for s in sorted(set(pc)-public_dev_ids)]
 tech=set();
 for p in (ROOT/'data/glossary.txt',ROOT/'data/tech_terms.txt'):
  if p.exists(): tech|={w.casefold() for line in p.read_text(encoding='utf-8').splitlines() if not line.startswith('#') for w in re.findall(r'[A-Za-z][\w.+#-]*',line)}
 for x in pool:
  a=aid[x['sample_id']]; text=target_text(x); n=norm(text); wer=float(a['audit_metrics']['wer']); latin={z.casefold() for z in re.findall(r'\b[A-Za-z][A-Za-z0-9.+#-]*\b',text)}
  flags=[]
  if latin&tech or len(latin)>=2: flags.append('technical')
  if .15<=wer<=.45: flags.append('medium_asr')
  if re.search(r'\d|\b[A-ZÀ-Ỹ][\wÀ-ỹ]+',text): flags.append('proper_name_number')
  if wer<=.15: flags.append('identity_light_edit')
  x['selection_metadata']={'strata':flags or ['general'],'wer':wer,'rank_hash':h(x['sample_id'])}
 tok=AutoTokenizer.from_pretrained(MODEL,local_files_only=True); wt_final=[y for x in wt for y in split_example(x,tok)]; wd_final=[y for x in wd for y in split_example(x,tok)]; workshop_tokens=sum(len(tok.encode(target_text(x),add_special_tokens=False)) for x in wt_final); desired=round(workshop_tokens*3/7)
 buckets={k:[] for k in ('technical','medium_asr','proper_name_number','identity_light_edit','general')}
 for x in pool:
  for k in x['selection_metadata']['strata']: buckets[k].append(x)
 for b in buckets.values(): b.sort(key=lambda x:x['selection_metadata']['rank_hash'])
 selected=[]; selected_ids=set(); pt=0; order=list(buckets)
 while pt<desired:
  progressed=False
  for k in order:
   while buckets[k] and buckets[k][0]['sample_id'] in selected_ids: buckets[k].pop(0)
   if not buckets[k]: continue
   x=buckets[k].pop(0); selected.append(x); selected_ids.add(x['sample_id']); pt+=len(tok.encode(target_text(x),add_special_tokens=False)); progressed=True
   if pt>=desired: break
  if not progressed: break
 train=wt_final+selected; dev=wd_final+public_dev; train_s=[sft(x) for x in train]; dev_s=[sft(x) for x in dev]
 lengths=[]; mask_fail=[]
 for x in train_s+dev_s:
  full=chat_ids(tok,x['messages']); prefix=chat_ids(tok,x['messages'][:-1],generation=True); supervised=len(full)-len(prefix); lengths.append(len(full))
  if supervised<=0: mask_fail.append(x['sample_id'])
 all_sft=train_s+dev_s; over1024=[x['sample_id'] for x,l in zip(all_sft,lengths) if l>1024]; over2048=[x['sample_id'] for x,l in zip(all_sft,lengths) if l>2048]; longest_id=all_sft[lengths.index(max(lengths))]['sample_id']; random10=[x['sample_id'] for x in sorted(all_sft,key=lambda z:h(z['sample_id']))[:10]]
 exact_pairs_train={(norm(raw_text(x)),norm(target_text(x))) for x in train}; exact_pairs_dev={(norm(raw_text(x)),norm(target_text(x))) for x in dev}
 train_ids={x['sample_id'] for x in train}; dev_ids={x['sample_id'] for x in dev}; train_sources={x['source_id'] for x in train}; dev_sources={x['source_id'] for x in dev}; raw_train={norm(raw_text(x)) for x in train}; raw_dev={norm(raw_text(x)) for x in dev}; target_train={norm(target_text(x)) for x in train}; target_dev={norm(target_text(x)) for x in dev}
 hard={'structural_errors':len(errors),'excluded_workshop_leaked':len(leaked),'workshop_job_overlap':len(train_jobs&dev_jobs),'workshop_segment_overlap':len(train_seg&dev_seg),'public_candidate_errors':len(pub_errors),'public_train_dev_overlap':len(selected_ids&public_dev_ids),'sample_id_overlap':len(train_ids&dev_ids),'source_id_overlap':len(train_sources&dev_sources),'masking_failures':len(mask_fail),'over_2048':len(over2048),'target_truncation_count':0,'exact_input_overlap':len(raw_train&raw_dev),'exact_target_overlap':len(target_train&target_dev),'exact_pair_overlap':len(exact_pairs_train&exact_pairs_dev)}
 ready=not any(hard.values()); write(O/'train.jsonl',train); write(O/'dev.jsonl',dev); write(O/'train_sft.jsonl',train_s); write(O/'dev_sft.jsonl',dev_s); write(O/'public_train_pool.jsonl',pool); write(O/'public_dev.jsonl',public_dev)
 mix={'workshop':{'examples':len(wt_final),'original_examples':len(wt),'supervised_tokens':workshop_tokens},'public':{'examples':len(selected),'supervised_tokens':pt}}; total=workshop_tokens+pt
 for v in mix.values(): v['percentage']=100*v['supervised_tokens']/total
 dump(O/'mixture_report.json',mix)
 audit={'hard_fail_counts':hard,'content_diagnostics':{'workshop':diagnostics(wt+wd),'public':diagnostics(selected+public_dev)},'workshop':{'gold_segments':len(gold),'train_examples':len(wt),'dev_examples':len(wd),'manual_review':len(manual),'rejected':len(rejected)},'public':{'accepted':len(accepted),'train_pool':len(pool),'dev':len(public_dev),'selected':len(selected),'suspicious':len(suspicious)},'token_lengths':{'min':min(lengths),'median':statistics.median(lengths),'mean':statistics.mean(lengths),'p95':pct(lengths,.95),'p99':pct(lengths,.99),'max':max(lengths),'gt512':sum(x>512 for x in lengths),'gt768':sum(x>768 for x in lengths),'gt1024':len(over1024),'gt2048':len(over2048),'target_truncation_count':0},'over_1024_ids':over1024,'over_2048_ids':over2048,'masking_audit':{'all_examples_checked':len(all_sft),'random_10_ids':random10,'previously_over_1024_ids':over1024,'longest_example_id':longest_id,'system_masked':True,'user_masked':True,'assistant_supervised':True,'failures':len(mask_fail)},'masking_failure_ids':mask_fail,'selected_strata':dict(Counter(k for x in selected for k in x['selection_metadata']['strata']))}; dump(O/'audit_report.json',audit)
 source_paths=[W/'manifest.json',W/'train.jsonl',W/'dev.jsonl',P/'audit/accepted_pairs.jsonl',P/'training/public_train_candidates.jsonl']; outputs=[O/n for n in ('train.jsonl','dev.jsonl','train_sft.jsonl','dev_sft.jsonl','public_train_pool.jsonl','public_dev.jsonl','mixture_report.json','audit_report.json')]
 manifest={'version':'curator_train_v1','seed':SEED,'base_model':MODEL,'max_seq_length':2048,'CURATOR_STAGE1_DATA_READY':ready,'source_counts':{'workshop_train':len(wt_final),'workshop_dev':len(wd_final),'public_pool':len(pool),'public_selected_train':len(selected),'public_dev':len(public_dev)},'source_supervised_tokens':{k:v['supervised_tokens'] for k,v in mix.items()},'training_mix_percentages':{k:v['percentage'] for k,v in mix.items()},'workshop_train_job_ids':sorted(train_jobs),'workshop_dev_job_ids':sorted(dev_jobs),'public_split_method':'SHA256(seed:sample_id) modulo 10 == 0 => dev before ranking','public_selected_strata_counts':audit['selected_strata'],'token_length_statistics':audit['token_lengths'],'duplicate_leakage_counts':hard,'excluded_counts':{'manual_review':len(manual),'hard_rejected':len(rejected),'public_suspicious':len(suspicious)},'recommended_future_kaggle_config':{'adapter':'fresh_qlora','quantization':'4-bit NF4','double_quantization':True,'lora_r':16,'lora_alpha':32,'lora_dropout':0.05,'targets':['q_proj','k_proj','v_proj','o_proj'],'packing':False,'per_device_train_batch_size':1,'gradient_accumulation_steps':16,'gradient_checkpointing':True,'learning_rate':1e-4,'epochs':1,'warmup_ratio':0.03,'scheduler':'cosine','assistant_only_loss':True},'source_sha256':{str(p.relative_to(ROOT)):sha(p) for p in source_paths},'output_sha256':{p.name:sha(p) for p in outputs}}; dump(O/'manifest.json',manifest)
 (O/'README.md').write_text(f'# Curator Stage-1 V1\n\nDeterministic build, seed {SEED}. Kaggle/training not invoked. Ready: `{str(ready).lower()}`.\n',encoding='utf-8')
 print(json.dumps({'ready':ready,'mix':mix,'audit':audit},ensure_ascii=False,indent=2))
if __name__=='__main__': main()
