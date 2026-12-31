# BloodCue Stream をビルドする

Windows x64 が対象です。Linux x86-64 から Blood 0.0.28 と Zig 0.14.1 でクロスビルドします。Docker や Go は不要です。必要なツールと照合値は [対応する Core のビルドガイド](https://github.com/sh4869221b/bloodcue-core/blob/8d3aa8f62325739621154ca5c1ff6ad7a2a8c935/docs/BUILD.md) にあります。

この例では `main` を取得します。PR の検証時は実行前に `BLOODCUE_REF` に対象のブランチ名を設定します。公開済みの版を再現するときは版タグを指定し、その版のビルドガイドと固定ツールを使ってください。

~~~bash
set -euo pipefail
git clone --recurse-submodules --branch "${BLOODCUE_REF:-main}" https://github.com/sh4869221b/bloodcue-stream.git
cd bloodcue-stream
git rev-parse HEAD
git ls-tree HEAD bloodcue-core
python3 bloodcue-core/tools/pin.py
export RUNNER_TEMP="$(mktemp -d)"
export GITHUB_ENV="$RUNNER_TEMP/tool-paths"
bloodcue-core/tools/ci-toolchain.sh
while IFS= read -r entry; do export "$entry"; done < "$GITHUB_ENV"
python3 -u bloodcue-core/tools/portable.py delivery
bloodcue-core/tools/ci-player.sh
(cd dist && sha256sum --check SHA256SUMS.txt)
sha256sum dist/BloodCueStreamProbe.exe
~~~

`dist/BloodCue-Stream-win-x64.zip` が通常の入口を持つ未署名の配布用ファイルです。`dist/BloodCueStreamProbe.exe` は検査専用です。既存クローンでサブモジュールがない場合は `git submodule update --init` を実行します。Core の固定コミットは `8d3aa8f62325739621154ca5c1ff6ad7a2a8c935` です。`--remote` を使うと別のコミットになり、照合が失敗する場合があります。

テスト用 HLS の生成には FFmpeg と OpenSSL のコマンドが必要です。Linux で同梱の合成動画を分割し、暗号化した比較用データも生成します。アプリの実行にはこの 2 つのコマンドは不要です。

## Windows 検査

同じコミットと Core を取得した専用の Windows x64 検証用ディレクトリに Linux で作った `dist` を移します。PowerShell 7 の `$zipHash` と `$probeHash` には Linux で確認した SHA-256 を小文字で渡します。

~~~powershell
$ErrorActionPreference = 'Stop'
./bloodcue-core/tests/windows-smoke.ps1 -Sha256 $zipHash -Stream
./bloodcue-core/tests/family-probe.ps1 -Product Stream -Sha256 $probeHash
~~~

Stream は FFmpeg で合成試料を再梱包した `dist/mock-hls` を使います。マニフェストは検査プログラムが読みます。外部の動画プレイヤーでは開きません。実アカウントを使う必要はありません。音声出力のある実機では 2 行目のプローブに `-RequireVoice` を指定できます。

### 長い動画のシークと受信量

対象の PR と同じコミットを使い、[HLS シークの再現手順と計測記録](SEEK.md) に従います。同じリポジトリからの PR に `[seek-diagnostics]` を指定すると、216 秒の合成 HLS を使って Windows のシークバー、映像・音声の位置、受信量、遅延と拒否からの復帰を 3 回ずつ調べます。

### AES-128 の合成配信テスト

以下のテストでは一時プロファイルを使います。検査用 EXE の隣に同梱の合成動画を置いてください。テスト鍵はダミーの固定値です。外部配信への通信や実際のログインは行いません。

~~~powershell
Copy-Item -LiteralPath bloodcue-core/testdata/sync.mp4 -Destination dist/sync.mp4
$trial = @('tests/hls_probe.py', '--exe', 'dist/BloodCueStreamProbe.exe', '--fixture', 'dist/mock-hls', '--identity')
python @trial
python @trial --decode
~~~

最初のコマンドはローカル HTTP で鍵の長さ・途中切断・権限エラー・キャンセルを確認し、再生用の動画データを非暗号化版とバイト単位で照合します。次のコマンドでは Media Foundation が映像と PCM 音声を読み、両方をシークします。

音声出力がある環境では `python @trial --engine` で再生・速度・音声・弾幕を、`python @trial --journey` で合成検索結果のダブルクリック、鍵の取得時の配信期限切れと再接続、画質切り替え、ログアウト後の公開再生を検査できます。

PR の `[daily-performance]` では、同じ画面構成を持つ v0.1.10 の検査用 EXE と描画結果、HLS の起動とシークを比較します。通常版 ZIP の再生比較は引き続き v0.1.3 が基準です。`[relay-diagnostics]` では高画質再生と長時間シークの問題を v0.1.9 で再現し、更新版での動作を確認します。

PR で 1080p60 の 1 倍・2 倍を配布版と比較する手順と、[NUCBOX での確認方法](https://github.com/sh4869221b/bloodcue-core/blob/8d3aa8f62325739621154ca5c1ff6ad7a2a8c935/docs/PERFORMANCE.md#nucbox) は Core の [性能測定記録](https://github.com/sh4869221b/bloodcue-core/blob/8d3aa8f62325739621154ca5c1ff6ad7a2a8c935/docs/PERFORMANCE.md) を参照してください。

Windows の目視確認には [確認票](https://github.com/sh4869221b/bloodcue-core/blob/8d3aa8f62325739621154ca5c1ff6ad7a2a8c935/docs/NUCBOX.md) を使います。main の Windows ジョブは通常版の検査成功後に `stream-windows-<commit>` を 1 日間保存します。公開するときは対象の main と Core の CI 成功、レビュー、バージョンと既存タグを確認します。検査済みの ZIP と SHA256SUMS.txt のみを取り出し、アプリと Core のコミットおよび SHA-256 を再確認します。main と同一のコミットに未使用の版タグを作成し、その版のリリースノート（[v0.1.12 の例](releases/v0.1.12.md)）とこの 2 ファイルを GitHub Release に使います。公開時に再ビルドしません。Scoop は公開後に別途更新します。
