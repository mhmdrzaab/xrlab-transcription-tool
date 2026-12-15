# Offline SAPI text-to-speech: tts.ps1 -Culture de-DE -TextFile in.txt -Out out.wav [-Rate 0]
# SYNTHETIC audio: for pipeline/structure tests only, never for accuracy claims.
param([string]$Culture, [string]$TextFile, [string]$Out, [int]$Rate = 0)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq $Culture } | Select-Object -First 1
if (-not $voice) { throw "No installed SAPI voice for $Culture" }
$s.SelectVoice($voice.VoiceInfo.Name)
$s.Rate = $Rate
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($Out, $fmt)
$s.Speak([IO.File]::ReadAllText($TextFile, [Text.Encoding]::UTF8))
$s.Dispose()
Write-Output "$Out ($($voice.VoiceInfo.Name))"
