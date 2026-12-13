# 読み上げツール (Ctrl+Alt+クリック)

画面上に丸いアイコンで常駐し、**Ctrl+Alt を押しながら画面上の文章を左クリック**すると、
その位置から文末までを読み上げる Windows 用ツールです。

## 起動・再起動・終了

| 操作 | 方法 |
|---|---|
| 起動 | **`launch.vbs` をダブルクリック**(コンソール窓なしで常駐) |
| 終了 | 画面上の丸いアイコンを**右クリック → 終了** |
| 再起動 | アイコンを**右クリック → 再起動**(読み始めが遅くなったときなど) |
| 自動再起動 | 起動から 6 時間たつと、読み上げも取得もしない時間が 10 分続いたところで自動で再起動する(長く動かし続けると調子が落ちることがあるため。設定はそのまま) |

起動中は画面に丸いアイコンが常に最前面で表示されます。
二重起動はできません(既に起動中の場合はメッセージが出ます)。

## 使い方

- **Ctrl+Alt + 左クリック** … クリックした位置から文末まで読み上げ
- **Esc** または **アイコンを左クリック** … 読み上げを停止
- **アイコンをドラッグ** … 好きな場所へ移動(位置は記憶されます)
- **アイコンを右クリック** … 停止 / 話速(スライダーで -10〜+10 を 1 刻み、0 が標準)/ 音声 / 再起動 / 終了

絵文字・装飾記号(★ ♪ → # など)と URL は読み飛ばします。

アイコンの色: 青 = 待機中、紫 = 読み上げ中、橙の点灯 = テキストを取得できなかった

設定は `config.json` に自動保存されます。

## 仕組み

- クリック検知: 低レベルマウスフック(Ctrl+Alt+クリックはアプリ側に渡らないよう抑制)
- テキスト取得: UI Automation の TextPattern でクリック位置〜文末を抽出
  (ブラウザ / メモ帳 / Word などで動作。テキストを公開しないアプリでは通知音+橙点灯)
- 読み上げ: Windows 標準の SAPI5(完全ローカル動作)
- 音声出力の起動: 読み上げ前に既定の出力へ無音を流し、動き出してから読み始める
  (Bluetooth 機器で読み始めが切れるのを防ぐ。読み終えて 30 秒で解放)

## セットアップ

```powershell
pip install -r requirements.txt
```

その後 `launch.vbs` をダブルクリック。

自然音声 (Nanami / Keita) も使うなら、続けて次を一度実行する
(アダプタと音声モデルの取得・展開・登録をまとめて行う。COM 登録で昇格を求められる):

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_natural_voice.ps1
```

`tools\` は容量が大きく git 管理外のため、クローン直後は入っていない。
実行しなくても Windows 標準の Haruka で動く。

## 自然な音声について (導入済み)

[NaturalVoiceSAPIAdapter](https://github.com/gexgd0419/NaturalVoiceSAPIAdapter) v0.2.9
導入済み(`tools\NaturalVoiceSAPIAdapter\Installer.exe`)。音声メニューに出る日本語音声:

- **Microsoft Nanami (Natural)** … 完全ローカルの自然音声(既定・推奨)
- Microsoft Nanami / Keita **Online** (Natural) … Edge のオンライン音声(要ネット・テキストが Microsoft に送信される)
- Microsoft Haruka Desktop … Windows 標準(機械的だが最軽量)

### ローカル自然音声の仕組み(重要)

Windows のナレーター用自然音声 v1.0.5(インストール済み)は復号キー変更により
アダプタから使えない。そのため **v1.0.4 の音声モデルを展開して使っている**:

- モデル置き場: `tools\NarratorVoices\Nanami_1.0.4\`(アダプタ公式 Wiki 記載のリンクから取得)
- レジストリ: `HKCU\Software\NaturalVoiceSAPIAdapter\Enumerator` の
  `NarratorVoicePath` = このリポジトリの `tools\NarratorVoices` の絶対パス
  (パスに非 ASCII 文字が含まれると音声の読み込みに失敗する)
- このフォルダに `Tokens.xml` を含む音声フォルダを追加すると他の声も増やせる
  (男性声 Keita v1.0.4 も同じ Wiki ページから入手可能)

## Windows 起動時に自動起動する

このフォルダで PowerShell を開いて一度実行すると、スタートアップにショートカットが
作られます:

```powershell
$dir = (Get-Location).Path
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut("$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\読み上げツール.lnk")
$s.TargetPath = "$env:SystemRoot\System32\wscript.exe"
$s.Arguments = "`"$dir\launch.vbs`""
$s.WorkingDirectory = $dir
$s.IconLocation = "$dir\icon.ico,0"
$s.Save()
```

リンク先を `launch.vbs` ではなく `wscript.exe` にしているのは、`.lnk` のリンク先が
実行ファイルでないとタスクバーにピン留めできないためです。デスクトップに置く
ショートカットも同じ形にしておくと、そのままピン留めできます。

## 制限事項

- テキストを UI Automation に公開しないアプリ(一部のゲーム、画像化された PDF 等)では
  読み上げできません。その場合は通知音が鳴り、アイコンが橙色に点灯します。
- クリック位置の特定に対応していないアプリでは、その画面の全文読み上げに
  フォールバックします。
