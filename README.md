# BloodCue Stream

[**Windows x64 v0.1.18**](https://github.com/sh4869221b/bloodcue-stream/releases/tag/v0.1.18) ・ [更新内容](docs/releases/v0.1.18.md) ・ [Windows CI](https://github.com/sh4869221b/bloodcue-stream/actions/workflows/windows.yml) ・ [機能対照表](docs/PARITY.md) ・ [ビルド](docs/BUILD.md)

ニコニコ動画を検索して視聴する Windows x64 プレイヤーです。検索、一覧、サムネイル、映像、音声、コメント、設定は Blood のネイティブ実装です。

![Stream の合成検索と再生画面](https://raw.githubusercontent.com/sh4869221b/bloodcue-core/99e110ac4424d09f6d03d848167ebed1f416cbbc/docs/screenshots/catalog-search-tags-sort.png)

`Ctrl+O` で語句・タグ・動画 ID・公式 URL を入力します。行をダブルクリックするか Enter で視聴します。投稿者、シリーズ、マイリスト、視聴履歴、画質選択と再接続にも対応します。`Ctrl+L` で一覧、`C` で弾幕表示を切り替えます。

`delivery` は視聴許可の応答と HLS の参照先を検査します。`source/relay` はセッション単位のループバックで Media Foundation にデータを供給します。対応する配信形式と正規の視聴権限が必要です。他のプレイヤーや隠しブラウザーを起動する経路はありません。保存先は `%LOCALAPPDATA%\BloodCueStream` です。

配信は初期化セグメント付きの fMP4 / CMAF 形式の HLS オンデマンド動画が対象です。別音声の AAC は映像と同じ時間軸で扱います。自動設定では許可された先頭の配信候補を使います。

**v0.1.1** では非暗号化配信に加え、[RFC 8216](https://www.rfc-editor.org/rfc/rfc8216.html#section-4.3.2.4) の `METHOD=AES-128` も扱います。対象は `KEYFORMAT` が省略または `"identity"` で、正規の視聴許可の範囲内で配信元から 16 バイトの鍵を受け取れる場合です。Windows の CNG で再生中に処理し、鍵をファイルやログに残しません。合成配信で検証しており、実サービスでの再生は未確認です。

DRM のライセンス処理、SAMPLE-AES、他の鍵形式、セッション鍵の先読み、ライブ、バイト範囲指定や不連続な配信には対応していません。権限がない場合に別の経路で再生する機能はありません。

## 通常コメント

ログイン確認済みならそのアカウントで、未ログインや失効時には公開分を自動で取得します。再生に使った動画情報からコメント用の送信先と対象を確認し、動画とログイン状態が一致する場合は取得から 60 秒未満で一度だけ利用します。自動取得のためにログイン画面を開くことはありません。

認証済みの現在コメントは表示専用です。保存する場合は **公開コメントを再取得** で公開分を取得できます。過去分の目標は初期状態で 0 件です。有効にした場合は別に確認した公開分を起点に、過去分を同じログインでだけ読める保護ファイルへ保存します。

## 描画方式を選ぶ

既定は **D3D11** です。**D3D12（実験版）** を試すには、`Ctrl+,` で設定の「一般」を開き、`End` で下端の「描画方式」に移動します。選択後にアプリを終了し、同じ設定で起動し直します。動画を開いた後の「使用中」で実際の方式を確認できます。旧実験版で最終描画だけを切り替えていた場合は D3D11 に戻ります。

D3D12 は対応 GPU で、条件を満たすプログレッシブ H.264（8 ビット 4:2:0 SDR）のデコード、色変換、拡大縮小、コメントと UI の合成、補助ウィンドウの描画、提示を行います。非対応の動画や環境、描画失敗時は D3D11 に自動で切り替えます。[実機での比較とログ採取](https://github.com/sh4869221b/bloodcue-core/blob/99e110ac4424d09f6d03d848167ebed1f416cbbc/docs/NUCBOX.md) では、普段の設定と分けて同じ動画を 2 方式で確認できます。

## 再生とコメントの設定

- **一般 → 音量の自動調整** は既定でオンです。再生開始時から選択した音声の本編用倍率を優先します。倍率が 1 ならそのまま、倍率を確認できない場合だけ再生済みの音声から推定し、−15 LUFS を超えた分だけ徐々に下げます。小さな音の増幅や追加通信は行いません。手動音量とミュートはそのまま使えます。
- **Ctrl+I → 関連作品** で、ニコニ・コモンズの公開されている親作品と子作品を確認できます。対応動画は **詳細** で確認してから再生できます。素材やイラストなどは公式 URL をコピーできます。
- **一般** で、設定・概要欄・コメント一覧などを開いている間の一時停止を選べます。初期状態では移動・サイズ変更中も再生を続けます。
- **過去・ログイン** で、過去分の取得間隔を 30～300 秒（既定 60 秒）に変更できます。サーバーの待機指定が優先されます。
- **コメント → 共有NG** は既定で無効です。弱・中・強を切り替えると、再取得せずに弾幕・一覧・密度へ反映します。

## インストール

[配布ページ](https://github.com/sh4869221b/bloodcue-stream/releases/tag/v0.1.18) の `BloodCue-Stream-win-x64.zip` と `SHA256SUMS.txt` を照合して新しいフォルダーに展開します。[Scoop バケット](https://github.com/sh4869221b/scoop-bucket) に登録後は `scoop install sh4869221b/bloodcue-stream` でも導入できます。インストール済みの場合はアプリを終了し、`scoop update bloodcue-stream` を実行します。Local とは別の設定とログイン状態を使います。

実行ファイルは未署名です。Windows 10 / 11 x64、AVX2、Media Foundation、Direct3D 11 と音声出力を使います。WebView2 は利用者が明示的に公式ログインを開いたときだけ必要です。認証済みセッションの再利用には Windows のユーザー保護を使用します。

[検証範囲](https://github.com/sh4869221b/bloodcue-core/blob/99e110ac4424d09f6d03d848167ebed1f416cbbc/docs/VERIFICATION.md) を確認し、別の検証用フォルダーへ展開します。PowerShell で次を実行すると、既存の保存先を使わずに 16 秒の合成デモを試せます。あらかじめ音量を下げてください。

~~~powershell
$trial = Join-Path $env:LOCALAPPDATA ('BloodCue-Trial-Stream-' + [guid]::NewGuid().ToString('N'))
.\BloodCueStream.exe --profile-dir $trial --demo
~~~

## 開発

[BloodCue Core](https://github.com/sh4869221b/bloodcue-core/blob/99e110ac4424d09f6d03d848167ebed1f416cbbc/README.md) のコミット `99e110ac4424d09f6d03d848167ebed1f416cbbc` をサブモジュールとして固定しています。両製品が共通の再生経路、音程保持、UI、テーマ、コメント管理と認証処理を使います。Blood 0.0.30 と Zig 0.14.1 でビルドします。実環境でのログイン、実配信・過去コメント、聴感、IME、実際のごみ箱の動作は自動検査の保証外です。

[操作ガイド](https://github.com/sh4869221b/bloodcue-core/blob/99e110ac4424d09f6d03d848167ebed1f416cbbc/GUIDE.md) · [設計](https://github.com/sh4869221b/bloodcue-core/blob/99e110ac4424d09f6d03d848167ebed1f416cbbc/docs/BLOOD.md) · [性能測定・比較手順](https://github.com/sh4869221b/bloodcue-core/blob/99e110ac4424d09f6d03d848167ebed1f416cbbc/docs/PERFORMANCE.md) · [実機確認票](https://github.com/sh4869221b/bloodcue-core/blob/99e110ac4424d09f6d03d848167ebed1f416cbbc/docs/NUCBOX.md) · [利用条件](LICENSE.md) · [第三者表記](NOTICES.md) · [BloodCue Local](https://github.com/sh4869221b/bloodcue-local)
