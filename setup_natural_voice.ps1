<#
.SYNOPSIS
  自然音声 (Microsoft Nanami / Keita) を SAPI から使えるようにする。

  NOTE: このファイルは UTF-8 BOM 付きで保存すること。Windows PowerShell 5.1 は
  BOM が無い .ps1 を ANSI (日本語環境では CP932) として読むため、日本語部分が
  壊れて構文エラーになる。

.DESCRIPTION
  NaturalVoiceSAPIAdapter を COM 登録し、音声モデル v1.0.4 を tools\NarratorVoices
  へ展開して、その場所をレジストリに登録する。

  Windows Store 版の音声 (v1.0.5) は復号キーが変更されアダプタから使えないため、
  最後に動作する v1.0.4 のモデルを別途展開して使う。v1.0.5 はそのまま残るので
  ナレーター本体の動作には影響しない。

  何度実行しても安全 (既にある物は再取得・再展開しない)。
  COM 登録には管理者権限が必要なため、昇格を求めるダイアログが出る。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\setup_natural_voice.ps1
#>
[CmdletBinding()]
param(
    # 展開する音声。既定は日本語の 2 種類。
    [string[]] $Voices = @('Nanami', 'Keita'),
    # モデルの展開のみ行い、COM 登録 (管理者権限) を省く。
    [switch] $SkipRegister
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$root      = Split-Path -Parent $MyInvocation.MyCommand.Path
$tools     = Join-Path $root 'tools'
$adapter   = Join-Path $tools 'NaturalVoiceSAPIAdapter'
$voiceRoot = Join-Path $tools 'NarratorVoices'

$ADAPTER_URL = 'https://github.com/gexgd0419/NaturalVoiceSAPIAdapter/releases/download/v0.2.9/NaturalVoiceSAPIAdapter_v0.2.9_x86_x64.zip'
# 音声モデル v1.0.4 の配布元 (アダプタ公式 Wiki "Narrator natural voice download links" 記載)
$VOICE_URL_FORMAT = 'https://dl.nvdacn.com/NVDA-Addons/TTS/NaturalVoices/MicrosoftWindows.Voice.ja-JP.{0}.1_1.0.4.0_x64__cw5n1h2txyewy.Msix'

function Write-Step($message) { Write-Host "==> $message" -ForegroundColor Cyan }

# 展開先の親フォルダに非 ASCII 文字が含まれると音声の読み込みに失敗する。
if ($voiceRoot -match '[^\x20-\x7E]') {
    throw "パスに非ASCII文字が含まれています: $voiceRoot`nASCII のみのパスへプロジェクトを移動してください。"
}

New-Item -ItemType Directory -Force -Path $tools, $voiceRoot | Out-Null

# ---- 1. アダプタ本体 ----

if (Test-Path (Join-Path $adapter 'x64\NaturalVoiceSAPIAdapter.dll')) {
    Write-Step "アダプタは展開済み: $adapter"
} else {
    Write-Step 'アダプタ v0.2.9 をダウンロード中...'
    $zip = Join-Path $tools 'adapter.zip'
    Invoke-WebRequest -Uri $ADAPTER_URL -OutFile $zip
    Expand-Archive -Path $zip -DestinationPath $adapter -Force
    Remove-Item $zip
    Write-Step "展開しました: $adapter"
}

# ---- 2. 音声モデル v1.0.4 ----

foreach ($name in $Voices) {
    $dest = Join-Path $voiceRoot "${name}_1.0.4"
    if (Test-Path (Join-Path $dest 'Tokens.xml')) {
        Write-Step "$name は展開済み: $dest"
        continue
    }

    $msix = Join-Path $tools "$name.msix"
    if (-not (Test-Path $msix)) {
        Write-Step "$name v1.0.4 をダウンロード中 (約 80MB)..."
        Invoke-WebRequest -Uri ($VOICE_URL_FORMAT -f $name) -OutFile $msix
    }

    Write-Step "$name を展開中..."
    # MSIX は ZIP なので Expand-Archive ではなく拡張子非依存の API で開く。
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
    [IO.Compression.ZipFile]::ExtractToDirectory($msix, $dest)
    Remove-Item $msix

    if (-not (Test-Path (Join-Path $dest 'Tokens.xml'))) {
        throw "$dest に Tokens.xml がありません。配布物の構成が変わった可能性があります。"
    }
}

# 親フォルダには音声フォルダ以外を置かないこと (置くと音声の読み込みに失敗する)。
$stray = Get-ChildItem $voiceRoot -File
if ($stray) {
    Write-Warning ("$voiceRoot に音声フォルダ以外のファイルがあります: " +
                   ($stray.Name -join ', ') + " — 読み込み失敗の原因になります。")
}

# ---- 3. モデルの場所をレジストリへ ----

Write-Step 'NarratorVoicePath を設定中...'
$key = 'HKCU:\Software\NaturalVoiceSAPIAdapter\Enumerator'
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name 'NarratorVoicePath' -Value $voiceRoot -Type String

# ---- 4. COM 登録 (要管理者権限) ----

if ($SkipRegister) {
    Write-Step 'COM 登録はスキップしました (-SkipRegister)'
} else {
    Write-Step 'アダプタを COM 登録中 (昇格ダイアログが出ます)...'
    foreach ($arch in @('x64', 'x86')) {
        $dll = Join-Path $adapter "$arch\NaturalVoiceSAPIAdapter.dll"
        $p = Start-Process regsvr32 -ArgumentList '/s', "`"$dll`"" -Verb RunAs -Wait -PassThru
        if ($p.ExitCode -ne 0) {
            Write-Warning ("$arch の登録に失敗しました (exit $($p.ExitCode))。" +
                           " $adapter\Installer.exe を手動で実行してください。")
        }
    }
}

# ---- 5. 確認 ----

Write-Step '利用可能な SAPI 音声:'
$sapi = New-Object -ComObject SAPI.SpVoice
$found = $false
for ($i = 0; $i -lt $sapi.GetVoices().Count; $i++) {
    $desc = $sapi.GetVoices().Item($i).GetDescription()
    if ($desc -match 'Natural') { $found = $true; Write-Host "  * $desc" -ForegroundColor Green }
    else { Write-Host "    $desc" }
}

if ($found) {
    Write-Host "`n完了。読み上げツールを再起動し、アイコン右クリック → 音声 で選んでください。" -ForegroundColor Green
} else {
    Write-Warning "自然音声が見つかりません。$adapter\Installer.exe を実行し、"
    Write-Warning "『Local voice path』に $voiceRoot を設定してください。"
}
