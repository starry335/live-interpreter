@echo off
setlocal
set "LI_EXPORT_SCRIPT=%~f0"
set "LI_EXPORT_DIR=%~dp0"
set "LI_TMP_PS1=%TEMP%\li_export_%RANDOM%_%RANDOM%.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$raw=[IO.File]::ReadAllText($env:LI_EXPORT_SCRIPT,[Text.Encoding]::UTF8); $p=($raw -split ('###__LI_PS_'+'PAYLOAD__###'),2)[1]; [IO.File]::WriteAllText($env:LI_TMP_PS1,$p,[Text.UTF8Encoding]::new($true))"
if errorlevel 1 exit /b 1
powershell -NoProfile -ExecutionPolicy Bypass -File "%LI_TMP_PS1%" %*
set "LI_RC=%ERRORLEVEL%"
del /f /q "%LI_TMP_PS1%" >nul 2>&1
if not "%LI_EXPORT_NO_PAUSE%"=="1" (
  if not "%LI_RC%"=="0" (
    echo.
    pause
  )
)
exit /b %LI_RC%
###__LI_PS_PAYLOAD__###
param(
    [ValidateSet("md", "txt")]
    [string]$Format = "md",
    [int]$Days = 0,
    [Parameter(Position=0)]
    [string]$WorkDir = "",
    [string]$OutFile = "",
    [switch]$NoOpen,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}

function Redact-Privacy([string]$Text) {
    if ([string]::IsNullOrEmpty($Text)) { return "" }
    $s = $Text
    $s = [regex]::Replace($s, '(?i)([A-Z]:\\Users\\)([^\\/:*?"<>|\r\n]+)', '$1<USER>')
    $s = [regex]::Replace($s, '(/Users/)([^/\s"''<>]+)', '$1<USER>')
    $s = [regex]::Replace($s, '\bws-[A-Za-z0-9_-]{6,}\b', '<REDACTED_WORKSPACE_ID>')
    $s = [regex]::Replace($s, '\bsk-[A-Za-z0-9_-]{8,}\b', '<REDACTED_API_KEY>')
    return $s
}

function Convert-LocalIsoToUtc([string]$Iso) {
    if ([string]::IsNullOrWhiteSpace($Iso)) { return "" }
    try {
        if ($Iso.EndsWith("Z") -or $Iso -match '[+-]\d{2}:\d{2}$') {
            $dto = [DateTimeOffset]::Parse($Iso, [System.Globalization.CultureInfo]::InvariantCulture)
            return $dto.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ", [System.Globalization.CultureInfo]::InvariantCulture)
        }
        $dt = [DateTime]::Parse($Iso, [System.Globalization.CultureInfo]::InvariantCulture)
        $local = [DateTime]::SpecifyKind($dt, [DateTimeKind]::Local)
        return $local.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ", [System.Globalization.CultureInfo]::InvariantCulture)
    } catch {
        return ""
    }
}

function Convert-UnixToUtc([double]$UnixSec) {
    try {
        $dto = [DateTimeOffset]::FromUnixTimeMilliseconds([int64][Math]::Round($UnixSec * 1000.0))
        return $dto.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ", [System.Globalization.CultureInfo]::InvariantCulture)
    } catch {
        return ""
    }
}

function Discover-RuntimeDirs([string]$ExplicitDir) {
    $candidates = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($ExplicitDir)) {
        if (Test-Path -LiteralPath $ExplicitDir -PathType Container) {
            $resolvedOnly = (Resolve-Path -LiteralPath $ExplicitDir).Path.TrimEnd('\')
            $candidates.Add($resolvedOnly)
            return $candidates
        }
        $candidates.Add($ExplicitDir)
    }
    $localApp = Join-Path $env:LOCALAPPDATA "LiveInterpreter"
    $settingsFile = Join-Path $localApp "settings.json"
    if (Test-Path -LiteralPath $settingsFile) {
        try {
            $cfg = Get-Content -LiteralPath $settingsFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg -and $cfg.work_dir -and -not [string]::IsNullOrWhiteSpace([string]$cfg.work_dir)) {
                $candidates.Add([string]$cfg.work_dir)
            }
        } catch {}
    }
    $candidates.Add((Join-Path $localApp "runtime"))
    if (-not [string]::IsNullOrWhiteSpace($env:LI_EXPORT_DIR)) {
        $scriptDir = $env:LI_EXPORT_DIR.TrimEnd('\')
        $candidates.Add((Join-Path $scriptDir "runtime"))
        $parentDir = Split-Path -Parent $scriptDir
        if ($parentDir) {
            $candidates.Add((Join-Path $parentDir "runtime"))
        }
    }

    $seen = @{}
    $found = New-Object System.Collections.Generic.List[string]
    foreach ($dir in $candidates) {
        if ([string]::IsNullOrWhiteSpace($dir)) { continue }
        if (Test-Path -LiteralPath $dir -PathType Container) {
            try {
                $resolved = (Resolve-Path -LiteralPath $dir).Path.TrimEnd('\')
                $key = $resolved.ToLowerInvariant()
                if (-not $seen.ContainsKey($key)) {
                    $seen[$key] = $true
                    $found.Add($resolved)
                }
            } catch {}
        }
    }
    return $found
}

function Format-DecisionEntry($Obj) {
    $parts = New-Object System.Collections.Generic.List[string]
    $lat = ""
    if ($null -ne $Obj.latency_ms -and [double]$Obj.latency_ms -gt 0) {
        $lat = ("{0:0.#}ms" -f [double]$Obj.latency_ms)
    }
    if ($Obj.shortcut -eq $true) {
        $rSummary = @()
        if ($Obj.reading) {
            foreach ($r in $Obj.reading) {
                $s = [string]$r.surface
                $b = [string]$r.best_name
                if ($s -and $b) { $rSummary += "$s->$b(d=$($r.distance))" }
            }
        }
        $extra = if ($rSummary.Count -gt 0) { ": " + ($rSummary -join ", ") } else { "" }
        $parts.Add("shortcut(读音直通$extra)")
    } elseif ($Obj.memory_hit -and [int]$Obj.memory_hit -gt 0 -and (-not $Obj.actions -or @($Obj.actions).Count -eq 0)) {
        $parts.Add("memory_hit=$($Obj.memory_hit)")
    }

    if ($Obj.actions) {
        foreach ($act in @($Obj.actions)) {
            $surf = [string]$act.surface
            $verdict = [string]$act.action
            $meta = New-Object System.Collections.Generic.List[string]
            if ($act.identity) { $meta.Add("identity=$($act.identity)") }
            elseif ($act.kind_choice) { $meta.Add("kind=$($act.kind_choice)") }
            elseif ($act.canonical) { $meta.Add("target=$($act.canonical)") }
            if ($null -ne $act.error_prob) { $meta.Add(("err={0:0.00}" -f [double]$act.error_prob)) }
            if ($null -ne $act.identity_confidence) { $meta.Add(("conf={0:0.00}" -f [double]$act.identity_confidence)) }
            elseif ($null -ne $act.kind_confidence) { $meta.Add(("conf={0:0.00}" -f [double]$act.kind_confidence)) }
            if ($act.ordinary_prob -and [double]$act.ordinary_prob -gt 0) { $meta.Add(("ord={0:0.00}" -f [double]$act.ordinary_prob)) }
            $metaStr = if ($meta.Count -gt 0) { " (" + ($meta -join ", ") + ")" } else { "" }
            $parts.Add("``$surf`` -> $verdict$metaStr")
        }
    }

    if ($Obj.drops -and @($Obj.drops).Count -gt 0) {
        $parts.Add("drops=[" + ((@($Obj.drops) | ForEach-Object { [string]$_ }) -join ", ") + "]")
    }
    if ($Obj.term_confirmed -and @($Obj.term_confirmed).Count -gt 0) {
        $parts.Add("confirmed=[" + ((@($Obj.term_confirmed) | ForEach-Object { [string]$_ }) -join ", ") + "]")
    }
    if ($Obj.term_blocked -and @($Obj.term_blocked).Count -gt 0) {
        $parts.Add("blocked=[" + ((@($Obj.term_blocked) | ForEach-Object { [string]$_ }) -join ", ") + "]")
    }
    if ($lat) { $parts.Add($lat) }
    return ($parts -join " | ")
}

function Build-LocalTimeIndex([string[]]$RuntimeDirs) {
    $index = @{}
    foreach ($rd in $RuntimeDirs) {
        foreach ($fname in @("qwen_asr.jsonl", "paraformer_mt.jsonl")) {
            $p = Join-Path $rd $fname
            if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { continue }
            try {
                $reader = [System.IO.StreamReader]::new($p, [System.Text.Encoding]::UTF8)
                try {
                    while ($null -ne ($line = $reader.ReadLine())) {
                        $line = $line.Trim()
                        if (-not $line.StartsWith("{")) { continue }
                        try { $obj = $line | ConvertFrom-Json } catch { continue }
                        $utc = ""
                        if ($obj.ts_utc) { $utc = [string]$obj.ts_utc }
                        elseif ($obj.time) { $utc = Convert-LocalIsoToUtc ([string]$obj.time) }
                        if (-not $utc) { continue }
                        $ev = [string]$obj.event
                        $sid = [string]$obj.sentence_id
                        $txt = ""
                        if ($obj.source) { $txt = [string]$obj.source }
                        elseif ($obj.committed) { $txt = [string]$obj.committed }
                        elseif ($obj.translation) { $txt = [string]$obj.translation }
                        $snip = if ($txt.Length -gt 32) { $txt.Substring(0, 32) } else { $txt }
                        if ($sid -and $snip) {
                            $k1 = "$ev|$sid|$snip"
                            if (-not $index.ContainsKey($k1)) { $index[$k1] = $utc }
                        }
                    }
                } finally { $reader.Dispose() }
            } catch {}
        }
    }
    return $index
}

function New-SessionObj([string]$SourceFile, [string]$DateTag) {
    return [ordered]@{
        SourceFile = $SourceFile
        DateTag = $DateTag
        StartUtc = ""
        AsrModel = ""
        MtModel = ""
        DecisionOn = $null
        DecisionTier = $null
        SourceLang = ""
        UtteranceOrder = (New-Object System.Collections.Generic.List[string])
        Utterances = @{}
        LastHeartbeatUtc = $null
        LastAudioMs = $null
        SessionUtcOrigin = $null
    }
}

function Get-OrCreateUtterance($Session, [string]$Sid) {
    if ([string]::IsNullOrWhiteSpace($Sid)) { $Sid = "unknown" }
    if (-not $Session.Utterances.ContainsKey($Sid)) {
        $Session.UtteranceOrder.Add($Sid)
        $Session.Utterances[$Sid] = [ordered]@{
            SentenceId = $Sid
            Utc = ""
            UtcApprox = $false
            BeginMs = $null
            EndMs = $null
            SourceFinal = ""
            SourceFallback = ""
            IsFinal = $false
            ChunkSources = @{}
            TranslationFinal = ""
            SentenceStateText = ""
            SentenceStateFinal = $false
            ChunkTranslations = @{}
            Decisions = (New-Object System.Collections.Generic.List[string])
            HotwordHits = (New-Object System.Collections.Generic.List[string])
            Notes = (New-Object System.Collections.Generic.List[string])
        }
    }
    return $Session.Utterances[$Sid]
}

function Resolve-EventUtc($Obj, $Session, $TimeIndex) {
    if ($Obj.ts_utc) { return ,@([string]$Obj.ts_utc, $false) }
    if ($Obj.time) {
        $u = Convert-LocalIsoToUtc ([string]$Obj.time)
        if ($u) { return ,@($u, $false) }
    }
    $ev = [string]$Obj.event
    $sid = [string]$Obj.sentence_id
    $txt = ""
    if ($Obj.source) { $txt = [string]$Obj.source }
    elseif ($Obj.committed) { $txt = [string]$Obj.committed }
    elseif ($Obj.translation) { $txt = [string]$Obj.translation }
    $snip = if ($txt.Length -gt 32) { $txt.Substring(0, 32) } else { $txt }
    if ($sid -and $snip) {
        $k1 = "$ev|$sid|$snip"
        if ($TimeIndex.ContainsKey($k1)) { return ,@($TimeIndex[$k1], $false) }
    }
    if ($null -ne $Session.SessionUtcOrigin -and $null -ne $Obj.begin_time) {
        try {
            $u = Convert-UnixToUtc ($Session.SessionUtcOrigin + ([double]$Obj.begin_time / 1000.0))
            if ($u) { return ,@($u, $true) }
        } catch {}
    }
    if ($null -ne $Session.LastHeartbeatUtc) {
        $u = Convert-UnixToUtc $Session.LastHeartbeatUtc
        if ($u) { return ,@($u, $true) }
    }
    return ,@("", $false)
}

function Parse-JsonlFile([string]$FilePath, [string]$DateTag, $TimeIndex, $AllSessions) {
    $current = $null
    $reader = [System.IO.StreamReader]::new($FilePath, [System.Text.Encoding]::UTF8)
    try {
        while ($null -ne ($line = $reader.ReadLine())) {
            $line = $line.Trim()
            if (-not $line.StartsWith("{")) { continue }
            try { $obj = $line | ConvertFrom-Json } catch { continue }
            $ev = [string]$obj.event
            if (-not $ev) { continue }

            if ($ev -eq "session_config") {
                if ($null -ne $current -and $current.UtteranceOrder.Count -gt 0) {
                    $AllSessions.Add($current)
                }
                $current = New-SessionObj $FilePath $DateTag
                $current.AsrModel = [string]$obj.model
                $current.SourceLang = [string]$obj.source_language
                $res = Resolve-EventUtc $obj $current $TimeIndex
                if ($res[0]) { $current.StartUtc = $res[0] }
                continue
            }

            if ($null -eq $current) {
                $current = New-SessionObj $FilePath $DateTag
            }

            if ($ev -eq "heartbeat") {
                if ($null -ne $obj.at) {
                    $atVal = [double]$obj.at
                    $current.LastHeartbeatUtc = $atVal
                    if (-not $current.StartUtc) { $current.StartUtc = Convert-UnixToUtc $atVal }
                    if ($null -eq $current.SessionUtcOrigin -and $null -ne $current.LastAudioMs) {
                        $current.SessionUtcOrigin = $atVal - ($current.LastAudioMs / 1000.0)
                    }
                }
                continue
            }

            if ($ev -eq "asr_config") {
                if ($obj.model) { $current.AsrModel = [string]$obj.model }
                if ($obj.mt_model) { $current.MtModel = [string]$obj.mt_model }
                if ($null -ne $obj.core_name_decision) { $current.DecisionOn = [bool]$obj.core_name_decision }
                if ($null -ne $obj.term_decision_tier) { $current.DecisionTier = [int]$obj.term_decision_tier }
                $res = Resolve-EventUtc $obj $current $TimeIndex
                if (-not $current.StartUtc -and $res[0]) { $current.StartUtc = $res[0] }
                continue
            }

            if ($ev -eq "usage_summary") {
                if (-not $current.AsrModel -and $obj.asr_model) { $current.AsrModel = [string]$obj.asr_model }
                if (-not $current.MtModel -and $obj.translation_model) { $current.MtModel = [string]$obj.translation_model }
                continue
            }

            if ($null -ne $obj.end_time) {
                try { $current.LastAudioMs = [double]$obj.end_time } catch {}
            } elseif ($null -ne $obj.begin_time) {
                try { $current.LastAudioMs = [double]$obj.begin_time } catch {}
            }

            if ($ev -in @("result", "chunk_result", "sentence_state", "core_name_decision", "hotword_hit", "context_bleed", "dual_asr")) {
                $sid = [string]$obj.sentence_id
                if (-not $sid) { continue }
                $utt = Get-OrCreateUtterance $current $sid
                $res = Resolve-EventUtc $obj $current $TimeIndex
                if ($res[0] -and (-not $utt.Utc -or ($utt.UtcApprox -and -not $res[1]))) {
                    $utt.Utc = $res[0]
                    $utt.UtcApprox = [bool]$res[1]
                    if (-not $current.StartUtc) { $current.StartUtc = $res[0] }
                }
                if ($null -ne $obj.begin_time -and $null -eq $utt.BeginMs) { $utt.BeginMs = [int64]$obj.begin_time }
                if ($null -ne $obj.end_time) { $utt.EndMs = [int64]$obj.end_time }

                switch ($ev) {
                    "result" {
                        $src = [string]$obj.source
                        $tr = [string]$obj.translation
                        if ($src) {
                            if ($obj.source_final -eq $true) {
                                $utt.SourceFinal = $src
                                $utt.IsFinal = $true
                            } elseif ($src.Length -gt $utt.SourceFallback.Length) {
                                $utt.SourceFallback = $src
                            }
                        }
                        if ($tr -and ($obj.translation_final -eq $true -or -not $utt.TranslationFinal)) {
                            $utt.TranslationFinal = $tr
                            if ($obj.translation_final -eq $true) { $utt.IsFinal = $true }
                        }
                    }
                    "chunk_result" {
                        $idx = if ($null -ne $obj.chunk_index) { [int]$obj.chunk_index } else { 0 }
                        $src = [string]$obj.source
                        $tr = [string]$obj.translation
                        $isFinal = ($obj.chunk_final -eq $true)
                        if ($isFinal) { $utt.IsFinal = $true }
                        if ($src -and ($isFinal -or -not $utt.ChunkSources.Contains($idx))) {
                            $utt.ChunkSources[$idx] = $src
                        }
                        if ($tr -and ($isFinal -or -not $utt.ChunkTranslations.Contains($idx))) {
                            $utt.ChunkTranslations[$idx] = $tr
                        }
                    }
                    "sentence_state" {
                        $c = [string]$obj.committed
                        $l = [string]$obj.live
                        $combined = if ($c -and $l) { "$c$l" } elseif ($c) { $c } else { $l }
                        if ($combined -and ($obj.sentence_final -eq $true -or -not $utt.SentenceStateFinal)) {
                            $utt.SentenceStateText = $combined
                            if ($obj.sentence_final -eq $true) {
                                $utt.SentenceStateFinal = $true
                                $utt.IsFinal = $true
                            }
                        }
                    }
                    "core_name_decision" {
                        $formatted = Format-DecisionEntry $obj
                        if ($formatted -and -not $utt.Decisions.Contains($formatted)) {
                            $utt.Decisions.Add($formatted)
                        }
                    }
                    "hotword_hit" {
                        if ($obj.terms) {
                            $pairs = @($obj.terms) | ForEach-Object { "$($_.source) => $($_.target)" }
                            $lineHit = $pairs -join ", "
                            if ($lineHit -and -not $utt.HotwordHits.Contains($lineHit)) {
                                $utt.HotwordHits.Add($lineHit)
                            }
                        }
                    }
                    "context_bleed" {
                        $note = "context_bleed($($obj.reason))"
                        if (-not $utt.Notes.Contains($note)) { $utt.Notes.Add($note) }
                    }
                    "dual_asr" {
                        if ($obj.conflict -eq $true) {
                            $note = "dual_asr_conflict"
                            if (-not $utt.Notes.Contains($note)) { $utt.Notes.Add($note) }
                        }
                    }
                }
            }
        }
    } finally { $reader.Dispose() }

    if ($null -ne $current -and $current.UtteranceOrder.Count -gt 0) {
        $AllSessions.Add($current)
    }
}

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Live Interpreter 转写日志导出工具（Windows 零依赖版）" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

$runtimeDirs = Discover-RuntimeDirs $WorkDir
if ($runtimeDirs.Count -eq 0) {
    Write-Host "[未找到日志目录] 请确认本机已运行过 Live Interpreter。" -ForegroundColor Red
    Write-Host "默认查找位置: $env:LOCALAPPDATA\LiveInterpreter\runtime" -ForegroundColor Yellow
    Write-Host "如果你修改过工作目录，可直接把运行目录拖到本 .bat 文件图标上运行。" -ForegroundColor Yellow
    exit 1
}

Write-Host ("已定位运行目录: " + ((@($runtimeDirs) | ForEach-Object { Redact-Privacy $_ }) -join "; "))

$cutoffDate = if ($Days -gt 0) { [DateTime]::Today.AddDays(-($Days - 1)) } else { $null }
$timeIndex = Build-LocalTimeIndex $runtimeDirs

$dailyFiles = New-Object System.Collections.Generic.List[object]
foreach ($rd in $runtimeDirs) {
    $logsRoot = Join-Path $rd "logs"
    if (Test-Path -LiteralPath $logsRoot -PathType Container) {
        $found = Get-ChildItem -LiteralPath $logsRoot -Recurse -Filter "events_*.jsonl" -File -ErrorAction SilentlyContinue | Sort-Object FullName
        foreach ($f in $found) {
            $dateTag = $f.Directory.Name
            if ($null -ne $cutoffDate) {
                try {
                    $d = [DateTime]::ParseExact($dateTag, "yyyy-MM-dd", [System.Globalization.CultureInfo]::InvariantCulture)
                    if ($d -lt $cutoffDate) { continue }
                } catch {}
            }
            $dailyFiles.Add([PSCustomObject]@{ Path = $f.FullName; DateTag = $dateTag })
        }
    }
}

$allSessions = New-Object System.Collections.Generic.List[object]
if ($dailyFiles.Count -gt 0) {
    foreach ($df in $dailyFiles) {
        Parse-JsonlFile $df.Path $df.DateTag $timeIndex $allSessions
    }
} else {
    foreach ($rd in $runtimeDirs) {
        foreach ($fname in @("qwen_asr.jsonl", "paraformer_mt.jsonl")) {
            $p = Join-Path $rd $fname
            if (Test-Path -LiteralPath $p -PathType Leaf) {
                $dt = (Get-Item -LiteralPath $p).LastWriteTime.ToString("yyyy-MM-dd")
                Parse-JsonlFile $p $dt $timeIndex $allSessions
            }
        }
    }
}

$totalUtterances = 0
$totalDecisions = 0
$validSessions = New-Object System.Collections.Generic.List[object]

foreach ($sess in $allSessions) {
    $items = New-Object System.Collections.Generic.List[object]
    foreach ($sid in $sess.UtteranceOrder) {
        $u = $sess.Utterances[$sid]
        $ja = $u.SourceFinal
        if (-not $ja -and $u.ChunkSources.Count -gt 0) {
            $keys = @($u.ChunkSources.Keys | Sort-Object)
            $ja = (($keys | ForEach-Object { [string]$u.ChunkSources[$_] }) -join "")
        }
        if (-not $ja) { $ja = $u.SourceFallback }

        $zh = $u.SentenceStateText
        if (-not $zh -and $u.ChunkTranslations.Count -gt 0) {
            $keys = @($u.ChunkTranslations.Keys | Sort-Object)
            $zh = (($keys | ForEach-Object { [string]$u.ChunkTranslations[$_] }) -join "")
        }
        if (-not $zh) { $zh = $u.TranslationFinal }

        $ja = (Redact-Privacy ([string]$ja)).Trim()
        $zh = (Redact-Privacy ([string]$zh)).Trim()
        if (-not $ja -and -not $zh) { continue }
        # Drop noisy unfinalized streaming partial fragments (no final flag, no translation, no decision)
        if (-not $u.IsFinal -and -not $zh -and $u.Decisions.Count -eq 0) { continue }

        $totalUtterances++
        $totalDecisions += $u.Decisions.Count
        $utcLabel = "unknown-utc"
        if ($u.Utc) {
            $utcLabel = if ($u.UtcApprox) { "~$($u.Utc)" } else { $u.Utc }
        }
        $items.Add([PSCustomObject]@{
            SentenceId = $sid
            Utc = $utcLabel
            BeginMs = $u.BeginMs
            EndMs = $u.EndMs
            Ja = $ja
            Zh = $zh
            Decisions = @($u.Decisions | ForEach-Object { Redact-Privacy $_ })
            HotwordHits = @($u.HotwordHits | ForEach-Object { Redact-Privacy $_ })
            Notes = @($u.Notes | ForEach-Object { Redact-Privacy $_ })
        })
    }
    if ($items.Count -gt 0) {
        $sessStart = $sess.StartUtc
        if (-not $sessStart -or ($items[0].Utc -ne "unknown-utc" -and -not $items[0].Utc.StartsWith("~"))) {
            foreach ($it in $items) {
                if ($it.Utc -ne "unknown-utc") {
                    $sessStart = $it.Utc.TrimStart("~")
                    break
                }
            }
        }
        if (-not $sessStart) { $sessStart = $sess.DateTag }
        $validSessions.Add([PSCustomObject]@{
            DateTag = $sess.DateTag
            StartUtc = $sessStart
            AsrModel = if ($sess.AsrModel) { $sess.AsrModel } else { "unknown" }
            MtModel = if ($sess.MtModel) { $sess.MtModel } else { "unknown" }
            DecisionOn = $sess.DecisionOn
            DecisionTier = $sess.DecisionTier
            Items = $items
        })
    }
}

if ($validSessions.Count -eq 0) {
    Write-Host "[没有可导出的转写记录] 目录下尚未产生带字幕内容的转写事件。" -ForegroundColor Yellow
    exit 2
}

$exportUtc = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ", [System.Globalization.CultureInfo]::InvariantCulture)
$stamp = [DateTime]::Now.ToString("yyyyMMdd_HHmmss")
if ([string]::IsNullOrWhiteSpace($OutFile)) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    if ([string]::IsNullOrWhiteSpace($desktop) -or -not (Test-Path -LiteralPath $desktop)) {
        $desktop = $runtimeDirs[0]
    }
    $OutFile = Join-Path $desktop ("LiveInterpreter_转写日志_${stamp}.${Format}")
}

$outParent = Split-Path -Parent $OutFile
if ($outParent -and -not (Test-Path -LiteralPath $outParent)) {
    New-Item -ItemType Directory -Path $outParent -Force | Out-Null
}

$sb = New-Object System.Text.StringBuilder
if ($Format -eq "md") {
    [void]$sb.AppendLine("# Live Interpreter 转写日志导出")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("- **导出时间 (UTC)**: $exportUtc")
    [void]$sb.AppendLine("- **统计**: 共 $($validSessions.Count) 场会话 · $totalUtterances 条转写 · $totalDecisions 条 Decision 判定")
    [void]$sb.AppendLine("- **隐私脱敏**: 已自动替换本机用户名路径与 Workspace ID；本文件**不包含任何 API Key**")
    [void]$sb.AppendLine("- **发送前自查**: 请用记事本快速浏览以下内容；如有误录到的私人对话或不愿分享的片段，直接删除对应段落并保存后再发送。")
    [void]$sb.AppendLine("- **时间说明**: 带 `~` 前缀的时间为旧版本日志依据 5 秒 UTC 心跳推算的近似 UTC 时间。")
    [void]$sb.AppendLine("")
    $sIdx = 0
    foreach ($vs in $validSessions) {
        $sIdx++
        $tierSuffix = if ($vs.DecisionTier) { " (tier=$($vs.DecisionTier))" } else { "" }
        $decStr = if ($vs.DecisionOn -eq $true) { "on$tierSuffix" } elseif ($vs.DecisionOn -eq $false) { "off" } else { "unknown" }
        [void]$sb.AppendLine("---")
        [void]$sb.AppendLine("")
        [void]$sb.AppendLine("## 会话 $sIdx | $($vs.StartUtc) | ASR: ``$($vs.AsrModel)`` | MT: ``$($vs.MtModel)`` | Decision: $decStr")
        [void]$sb.AppendLine("")
        foreach ($it in $vs.Items) {
            $offsetStr = if ($null -ne $it.BeginMs -and $null -ne $it.EndMs) { " ($($it.BeginMs)-$($it.EndMs)ms)" } else { "" }
            [void]$sb.AppendLine("### [$($it.Utc)] #$($it.SentenceId)$offsetStr")
            if ($it.Ja) { [void]$sb.AppendLine("- **日文**: $($it.Ja)") }
            if ($it.Zh) { [void]$sb.AppendLine("- **中文**: $($it.Zh)") }
            foreach ($d in $it.Decisions) { [void]$sb.AppendLine("- **Decision**: $d") }
            if ($it.HotwordHits.Count -gt 0) { [void]$sb.AppendLine("- **热词命中**: " + ($it.HotwordHits -join "; ")) }
            if ($it.Notes.Count -gt 0) { [void]$sb.AppendLine("- **备注**: " + ($it.Notes -join "; ")) }
            [void]$sb.AppendLine("")
        }
    }
} else {
    [void]$sb.AppendLine("============================================================")
    [void]$sb.AppendLine("Live Interpreter 转写日志导出")
    [void]$sb.AppendLine("导出时间 (UTC): $exportUtc")
    [void]$sb.AppendLine("统计: 共 $($validSessions.Count) 场会话 | $totalUtterances 条转写 | $totalDecisions 条 Decision 判定")
    [void]$sb.AppendLine("隐私脱敏: 已自动替换本机用户名路径与 Workspace ID；不含任何 API Key。")
    [void]$sb.AppendLine("提示: 发送前请浏览内容，如有不愿分享的片段可直接删除后保存。")
    [void]$sb.AppendLine("============================================================")
    [void]$sb.AppendLine("")
    $sIdx = 0
    foreach ($vs in $validSessions) {
        $sIdx++
        $tierSuffix = if ($vs.DecisionTier) { " (tier=$($vs.DecisionTier))" } else { "" }
        $decStr = if ($vs.DecisionOn -eq $true) { "on$tierSuffix" } elseif ($vs.DecisionOn -eq $false) { "off" } else { "unknown" }
        [void]$sb.AppendLine("------------------------------------------------------------")
        [void]$sb.AppendLine("[会话 $sIdx] $($vs.StartUtc) | ASR=$($vs.AsrModel) | MT=$($vs.MtModel) | Decision=$decStr")
        [void]$sb.AppendLine("------------------------------------------------------------")
        foreach ($it in $vs.Items) {
            [void]$sb.AppendLine("[$($it.Utc)] #$($it.SentenceId)")
            if ($it.Ja) { [void]$sb.AppendLine("  JA: $($it.Ja)") }
            if ($it.Zh) { [void]$sb.AppendLine("  ZH: $($it.Zh)") }
            foreach ($d in $it.Decisions) { [void]$sb.AppendLine("  DECISION: $d") }
            if ($it.HotwordHits.Count -gt 0) { [void]$sb.AppendLine("  HOTWORDS: " + ($it.HotwordHits -join "; ")) }
            if ($it.Notes.Count -gt 0) { [void]$sb.AppendLine("  NOTES: " + ($it.Notes -join "; ")) }
            [void]$sb.AppendLine("")
        }
    }
}

$utf8Bom = [System.Text.UTF8Encoding]::new($true)
[System.IO.File]::WriteAllText($OutFile, $sb.ToString(), $utf8Bom)

Write-Host ""
Write-Host "导出成功！" -ForegroundColor Green
Write-Host "  文件位置: $OutFile"
Write-Host "  统计结果: 共 $($validSessions.Count) 场会话 / $totalUtterances 条转写 / $totalDecisions 条 Decision 判定"
Write-Host "  隐私提示: 即将自动用记事本打开文件，请检查无隐私内容后直接发送该文件即可。" -ForegroundColor Yellow

if (-not $NoOpen) {
    try { Start-Process -FilePath "notepad.exe" -ArgumentList @($OutFile) } catch {}
    try { Start-Process -FilePath "explorer.exe" -ArgumentList @("/select,`"$OutFile`"") } catch {}
}
exit 0
