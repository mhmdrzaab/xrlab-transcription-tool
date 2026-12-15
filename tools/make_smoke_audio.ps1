# Generates SYNTHETIC smoke-test audio with the offline Windows SAPI voices.
# Use ONLY for "does the pipeline run" checks. Never for accuracy numbers.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root "tests\data\smoke"
New-Item -ItemType Directory -Force $out | Out-Null
Add-Type -AssemblyName System.Speech

$items = @(
  @{ lang = "de"; culture = "de-DE"; text = "Wir beginnen heute mit der Untersuchung des Raumes. Die Messung dauert ungefähr zehn Minuten." },
  @{ lang = "en"; culture = "en-US"; text = "We are starting today with the inspection of the room. The measurement takes about ten minutes." }
)
foreach ($it in $items) {
  $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $voice = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq $it.culture } | Select-Object -First 1
  if (-not $voice) { throw "No installed SAPI voice for $($it.culture)" }
  $s.SelectVoice($voice.VoiceInfo.Name)
  $fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
  $wav = Join-Path $out "$($it.lang)_smoke.wav"
  $s.SetOutputToWaveFile($wav, $fmt)
  $s.Speak($it.text)
  $s.Dispose()
  [IO.File]::WriteAllText((Join-Path $out "$($it.lang)_smoke.txt"), $it.text, (New-Object Text.UTF8Encoding($false)))
  Write-Output "wrote $wav ($($voice.VoiceInfo.Name))"
}
