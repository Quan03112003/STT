"use client";
import { useState } from "react";
import { ApiError, api } from "@/lib/api";
import type { TranscriptionResult } from "@/types/voice";
export function useTranscription(){const[status,setStatus]=useState<"idle"|"processing"|"done">("idle");const[progress,setProgress]=useState(0);const[result,setResult]=useState<TranscriptionResult|null>(null);const[error,setError]=useState<string|null>(null);async function transcribe(file:File){setStatus("processing");setProgress(12);setError(null);const timer=setInterval(()=>setProgress(p=>Math.min(p+9,91)),320);try{const data=await api.transcribeFile(file);setResult(data);setProgress(100);setStatus("done")}catch(e){setError(e instanceof ApiError?e.message:"Xử lý file thất bại");setStatus("idle")}finally{clearInterval(timer)}}function reset(){setStatus("idle");setProgress(0);setResult(null);setError(null)}return{status,progress,result,error,transcribe,reset}}
