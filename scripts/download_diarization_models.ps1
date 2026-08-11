# Tải model sherpa-onnx cho speaker diarization (chạy 1 lần).
# Usage: powershell -ExecutionPolicy Bypass -File scripts\download_diarization_models.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$OutDir = Join-Path $Root "models\diarization"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$SegUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
$EmbUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
$TestUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/0-four-speakers-zh.wav"

$SegTar = Join-Path $OutDir "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
$EmbOnnx = Join-Path $OutDir "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
$SegDir = Join-Path $OutDir "sherpa-onnx-pyannote-segmentation-3-0"
$TestWav = Join-Path $OutDir "0-four-speakers-zh.wav"

function Download-IfMissing($Url, $Dest) {
    if (Test-Path $Dest) {
        Write-Host "OK (exists): $Dest"
        return
    }
    Write-Host "Downloading $Url ..."
    Invoke-WebRequest -Uri $Url -OutFile $Dest -UseBasicParsing
    Write-Host "Saved: $Dest"
}

Download-IfMissing $EmbUrl $EmbOnnx
Download-IfMissing $TestUrl $TestWav

if (-not (Test-Path (Join-Path $SegDir "model.onnx"))) {
    Download-IfMissing $SegUrl $SegTar
    Write-Host "Extracting segmentation model..."
    # tar có sẵn trên Windows 10+
    tar -xjf $SegTar -C $OutDir
    Remove-Item $SegTar -Force -ErrorAction SilentlyContinue
} else {
    Write-Host "OK (exists): $SegDir\model.onnx"
}

Write-Host ""
Write-Host "Done. Expected files:"
Write-Host "  $SegDir\model.onnx"
Write-Host "  $EmbOnnx"
Write-Host "  $TestWav (optional smoke test)"
