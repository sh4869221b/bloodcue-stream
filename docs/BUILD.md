# BloodCue Stream をビルドする

Windows x64 が対象です。Linux x86-64 から Blood 0.0.28 と Zig 0.14.1 でクロスビルドします。Docker や Go は不要です。必要なツールと照合値は [対応する Core のビルドガイド](https://github.com/sh4869221b/bloodcue-core/blob/1e3fa914f877919044fd2a288612ab7be7eb26c9/docs/BUILD.md) にあります。

この例では `main` を取得します。PR の検証時は実行前に `BLOODCUE_REF` に対象のブランチ名を設定します。公開済みの版を再現するときは版タグを指定し、その版のビルドガイドと固定ツールを使ってください。

~~~bash
set -euo pipefail
git clone --recurse-submodules --branch "${BLOODCUE_REF:-main}" https://github.com/sh4869221b/bloodcue-stream.git
cd bloodcue-stream
git rev-parse HEAD
git ls-tree HEAD bloodcue-core
python3 bloodcue-core/tools/pin.py
/usr/bin/python3 bloodcue-core/tools/ci_contracts.py Stream
python3 tests/hls_seek_test.py -v
export RUNNER_TEMP="$(mktemp -d)"
export GITHUB_ENV="$RUNNER_TEMP/tool-paths"
bloodcue-core/tools/ci-toolchain.sh
while IFS= read -r entry; do export "$entry"; done < "$GITHUB_ENV"
python3 -u bloodcue-core/tools/portable.py delivery
bloodcue-core/tools/ci-player.sh
(cd dist && sha256sum --check SHA256SUMS.txt)
sha256sum dist/BloodCueStreamProbe.exe
~~~

`dist/BloodCue-Stream-win-x64.zip` が通常の入口を持つ未署名の配布用ファイルです。`dist/BloodCueStreamProbe.exe` は検査専用です。既存クローンでサブモジュールがない場合は `git submodule update --init` を実行します。Core の固定コミットは `1e3fa914f877919044fd2a288612ab7be7eb26c9` です。`--remote` を使うと別のコミットになり、照合が失敗する場合があります。

設定と成果物の検査には Ubuntu の `python3-yaml` を使います。CI ではこの検査とログイン境界、シーク時の受信量の計算を先に判定できます。時間制限のある配信テストの探索は専用の Linux ジョブで実施します。

HLS の検査素材は FFmpeg で同梱の `sync.mp4` を再圧縮せずに映像と音声に分け、OpenSSL で比較用の暗号化版も作ります。出力は `dist/mock-hls/split` と `dist/mock-hls/identity` です。アプリの実行にこの 2 つのコマンドは不要です。

## Windows 検査

同じコミットと Core を取得した専用の Windows x64 検証用ディレクトリに Linux で作った `dist` を移します。PowerShell 7 の `$zipHash` と `$probeHash` には Linux で確認した SHA-256 を小文字で渡します。

~~~powershell
$ErrorActionPreference = 'Stop'
./bloodcue-core/tests/windows-smoke.ps1 -Sha256 $zipHash -Stream
./bloodcue-core/tests/family-probe.ps1 -Product Stream -Sha256 $probeHash
~~~

通常版 ZIP の検査は展開した EXE でオフラインのデモを再生し、左右キーでシークした後の表示とコメント時刻を確認します。共通プローブはウィンドウ操作、描画デバイス喪失時の復旧、ログイン画面の後始末、遅延した設定保存と再起動時の復元を検査します。音声出力のある実機では `family-probe.ps1` に `-RequireVoice` を指定できます。

### AES-128 の合成配信テスト

以下のテストでは一時プロファイルを使います。検査用 EXE の隣に同梱の合成動画を置いてください。テスト鍵はダミーの固定値です。外部配信への通信や実際のログインは行いません。

~~~powershell
$exe = 'dist/BloodCueStreamProbe.exe'
if ((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne $probeHash) { throw 'Stream probe mismatch' }
Copy-Item -LiteralPath bloodcue-core/testdata/sync.mp4 -Destination dist/sync.mp4
$trial = @('tests/hls_probe.py', '--exe', $exe, '--fixture', 'dist/mock-hls', '--identity')
python @trial --suite --stall-ms 300
if ($LASTEXITCODE -ne 0) { throw 'HLS プローブに失敗しました' }
~~~

CI の `--suite` は検査版を 3 回起動します。平文リレーの前に WinHTTP の応答を検査し、保護付きリレーの前に Media Foundation の復号とシークを検査します。各リレーを停止してから次へ進み、最後の再生試験は別のプロファイルで実行します。個別に調べる場合は上記の `python @trial` に次のようにオプションを指定できます。

- 追加のオプションを省くと WinHTTP の応答長、途中切断、権限エラー、キャンセルをローカル HTTP で確認し、Windows のリレーから読み出した通常版と暗号化版の映像・音声データをバイト単位で照合します。
- `--decode` は Media Foundation で映像と PCM 音声を読み、両方をシークします。
- `--journey --stall-ms 300` は合成検索結果から再生し、鍵と配信 URL の期限切れ、画質変更、再接続、ログアウト後の公開再生を調べます。再生を切り替える際に対象の断片だけ応答を 300 ms 遅らせ、実際に受信待ちの間にキャンセルしたことを時刻で照合します。出力は合成 PCM 時計を使うため、スピーカーの動作は別途確認します。

### シークと配布用 ZIP

CI では長い動画での時刻計算を、432 秒分の合成メタデータで検査します。216 秒の動画生成を伴う [シークと受信量の計測](SEEK.md) と [旧版との性能比較](https://github.com/sh4869221b/bloodcue-core/blob/1e3fa914f877919044fd2a288612ab7be7eb26c9/docs/PERFORMANCE.md) は過去の記録と個別の再現手順です。PR の指定でこれらの計測が起動することはありません。

同じリポジトリの PR 本文に `[windows-artifact]` を含めて実行すると、Windows 検査を通過し SHA-256 を再照合した通常版 ZIP と `SHA256SUMS.txt` だけを `stream-diagnostics-<PR の head SHA>` として 7 日間保存します。

Windows の目視確認には [確認票](https://github.com/sh4869221b/bloodcue-core/blob/1e3fa914f877919044fd2a288612ab7be7eb26c9/docs/NUCBOX.md) を使います。main の Windows ジョブは通常版の検査成功後に `stream-windows-<commit>` を 1 日間保存します。公開するときは対象の main と Core の CI 成功、レビュー、バージョンと既存タグを確認します。検査済みの ZIP と SHA256SUMS.txt のみを取り出し、アプリと Core のコミットおよび SHA-256 を再確認します。main と同一のコミットに未使用の版タグを作成し、その版のリリースノート（[v0.1.14 の例](releases/v0.1.14.md)）とこの 2 ファイルを GitHub Release に使います。公開時に再ビルドしません。Scoop は公開後に別途更新します。
