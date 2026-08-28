from __future__ import annotations
import hashlib,json,re,statistics
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]; BASE=ROOT/'Finetune/curator_finetune/data/public_v1'
PAIR=BASE/'phowhisper_output/public_pairs.jsonl'; AUDIT=BASE/'audit'; TRAIN=BASE/'training'
def rows(p): return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if x.strip()]
def write(p,rs): p.parent.mkdir(parents=True,exist_ok=True); p.write_text(''.join(json.dumps(r,ensure_ascii=False,sort_keys=True)+'\n' for r in rs),encoding='utf-8')
def norm(s): return re.sub(r'[^\w]+',' ',s.casefold()).strip()
def dist(a,b):
 a,b=a.split(),b.split(); d=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  n=[i]+[0]*len(b)
  for j,y in enumerate(b,1): n[j]=min(n[j-1]+1,d[j]+1,d[j-1]+(x!=y))
  d=n
 return d[-1]/max(1,len(b))
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 data=rows(PAIR); seen=set(); accepted=[]; suspicious=[]; rejected=[]; wers=[]; cers=[]; identities=lights=0
 for r in data:
  raw=r.get('text_raw') or ''; ref=r.get('text_reference') or ''; reasons=[]; hard=[]
  if r.get('phowhisper_status')!='success': hard.append('failed_phowhisper')
  if not raw.strip(): hard.append('empty_raw')
  if not ref.strip(): hard.append('empty_reference')
  if r['sample_id'] in seen: hard.append('duplicate_id')
  seen.add(r['sample_id']); nr,nf=norm(raw),norm(ref); ratio=len(nr)/max(1,len(nf)); sim=SequenceMatcher(None,nr,nf).ratio()
  w=dist(nr,nf); c=dist(' '.join(nr),' '.join(nf)); wers.append(w); cers.append(c)
  if nr==nf: identities+=1
  elif w<=.15: lights+=1
  if ratio>3 or ratio<.33: reasons.append('extreme_length_ratio')
  if sim<.1: reasons.append('extremely_low_similarity')
  out={**r,'audit_metrics':{'wer':w,'cer':c,'similarity':sim,'length_ratio':ratio},'audit_reasons':hard or reasons}
  (rejected if hard else suspicious if reasons else accepted).append(out)
 write(AUDIT/'accepted_pairs.jsonl',accepted); write(AUDIT/'suspicious_pairs.jsonl',suspicious); write(AUDIT/'rejected_pairs.jsonl',rejected)
 candidates=[{'sample_id':r['sample_id'],'source_type':'public','source':r['source'],'source_id':r['sample_id'],'input_segments':[{'id':'S1','text':r['text_raw']}],'target_segments':[{'id':'S1','text':r['text_reference']}],'label_source':'official_reference','license':r.get('license'),'provenance':{'source_split':r.get('source_split'),'source_key':r.get('source_key'),'audio_path':r.get('audio_path'),'phowhisper_config':r.get('phowhisper_config')}} for r in accepted]
 write(TRAIN/'public_train_candidates.jsonl',candidates)
 report={'total_pairs':len(data),'accepted':len(accepted),'suspicious':len(suspicious),'rejected':len(rejected),'duplicate_ids':len(data)-len(seen),'empty_raw':sum(not(r.get('text_raw')or'').strip() for r in data),'empty_reference':sum(not(r.get('text_reference')or'').strip() for r in data),'wer_mean':statistics.mean(wers),'cer_mean':statistics.mean(cers),'identity_count':identities,'light_edit_count':lights,'identity_light_edit_percentage':100*(identities+lights)/len(data),'source_distribution':dict(Counter(r['source'] for r in data))}
 (AUDIT/'audit_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
 manifest={'PUBLIC_V1_READY_FOR_TRAINING':False,'stage_a_pass':True,'phowhisper_pass':len(data)==976 and not rejected,'audit_pass':not rejected,'sources':{'fleurs':{'ready':True,'hours':sum(r['duration_seconds'] for r in data)/3600},'vivos':{'ready':False},'common_voice':{'ready':False},'vietspeech':{'ready':False}},'accepted_pairs':len(accepted),'suspicious_pairs':len(suspicious),'rejected_pairs':len(rejected),'public_train_candidates':len(candidates),'readiness_reason':'Intended 9h source mix incomplete; external sources blocked','sha256':{}}
 paths=[BASE/'manifests/selected_samples.jsonl',BASE/'manifests/manifest.json',PAIR,AUDIT/'audit_report.json',AUDIT/'accepted_pairs.jsonl',AUDIT/'suspicious_pairs.jsonl',AUDIT/'rejected_pairs.jsonl',TRAIN/'public_train_candidates.jsonl']
 manifest['sha256']={str(p.relative_to(BASE)):sha(p) for p in paths}; (TRAIN/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2,sort_keys=True)+'\n'); manifest['sha256']['training/manifest.json']=sha(TRAIN/'manifest.json'); (TRAIN/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'report':report,'manifest':manifest},ensure_ascii=False,indent=2))
if __name__=='__main__': main()
