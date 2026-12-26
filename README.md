# BloodCue Stream

[**Windows x64 v0.1.1**](https://github.com/sh4869221b/bloodcue-stream/releases/tag/v0.1.1) ・ [Windows CI](https://github.com/sh4869221b/bloodcue-stream/actions/workflows/windows.yml) ・ [機能対照表](docs/PARITY.md) ・ [ビルド](docs/BUILD.md)

ニコニコ動画を検索して視聴する Windows x64 プレイヤーです。検索、一覧、サムネイル、映像、音声、コメント、設定は Blood のネイティブ実装です。

![Stream の合成検索と再生画面](https://raw.githubusercontent.com/sh4869221b/bloodcue-core/344cef58bac0c82dd4eaae15f57783f8858b3c2d/docs/screenshots/catalog-search-tags-sort.png)

`Ctrl+O` で語句・タグ・動画 ID・公式 URL を入力します。行をダブルクリックするか Enter で視聴します。投稿者、シリーズ、マイリスト、視聴履歴、画質選択と再接続にも対応します。`Ctrl+L` で一覧、`C` で弾幕表示を切り替えます。

`delivery` は視聴許可の応答と HLS の参照先を検査します。`source/relay` はセッション単位のループバックで Media Foundation にデータを供給します。対応する配信形式と正規の視聴権限が必要です。他のプレイヤーや隠しブラウザーを起動する経路はありません。保存先は `%LOCALAPPDATA%\BloodCueStream` です。

配信は初期化セグメント付きの fMP4 / CMAF 形式の HLS オンデマンド動画が対象です。別音声の AAC は映像と同じ時間軸で扱います。自動設定では許可された先頭の配信候補を使います。

**v0.1.1** では非暗号化配信に加え、[RFC 8216](https://www.rfc-editor.org/rfc/rfc8216.html#section-4.3.2.4) の `METHOD=AES-128` も扱います。対象は `KEYFORMAT` が省略または `"identity"` で、正規の視聴許可の範囲内で配信元から 16 バイトの鍵を受け取れる場合です。Windows の CNG で再生中に処理し、鍵をファイルやログに残しません。合成配信で検証しており、実サービスでの再生は未確認です。

DRM のライセンス処理、SAMPLE-AES、他の鍵形式、セッション鍵の先読み、ライブ、バイト範囲指定や不連続な配信には対応していません。権限がない場合に別の経路で再生する機能はありません。

## インストール

[配布ページ](https://github.com/sh4869221b/bloodcue-stream/releases/tag/v0.1.1) の `BloodCue-Stream-win-x64.zip` と `SHA256SUMS.txt` を照合して新しいフォルダーに展開します。[Scoop バケット](https://github.com/sh4869221b/scoop-bucket) に登録後は `scoop install sh4869221b/bloodcue-stream` でも導入できます。インストール済みの場合はアプリを終了し、`scoop update bloodcue-stream` を実行します。Local とは別の設定とログイン状態を使います。

実行ファイルは未署名です。Windows 10 / 11 x64、AVX2、Media Foundation、Direct3D 11 と音声出力を使います。WebView2 は利用者が明示的に公式ログインを開いたときだけ必要です。認証済みセッションの再利用には Windows のユーザー保護を使用します。

[検証範囲](https://github.com/sh4869221b/bloodcue-core/blob/344cef58bac0c82dd4eaae15f57783f8858b3c2d/docs/VERIFICATION.md) を確認し、別の検証用フォルダーへ展開します。PowerShell で次を実行すると、既存の保存先を使わずに 16 秒の合成デモを試せます。あらかじめ音量を下げてください。

~~~powershell
$trial = Join-Path $env:LOCALAPPDATA ('BloodCue-Trial-Stream-' + [guid]::NewGuid().ToString('N'))
.\BloodCueStream.exe --profile-dir $trial --demo
~~~

## 開発

[BloodCue Core](https://github.com/sh4869221b/bloodcue-core/blob/344cef58bac0c82dd4eaae15f57783f8858b3c2d/README.md) の `344cef58bac0c82dd4eaae15f57783f8858b3c2d` をサブモジュールとして固定しています。両製品が共通の再生経路、音程保持、UI、テーマ、コメント管理と認証処理を使います。Blood 0.0.23 と Zig 0.14.1 でビルドします。実環境でのログイン、実配信・過去コメント、聴感、IME、実際のごみ箱の動作は自動検査の保証外です。

[操作ガイド](https://github.com/sh4869221b/bloodcue-core/blob/344cef58bac0c82dd4eaae15f57783f8858b3c2d/GUIDE.md) · [設計](https://github.com/sh4869221b/bloodcue-core/blob/344cef58bac0c82dd4eaae15f57783f8858b3c2d/docs/BLOOD.md) · [実機確認票](https://github.com/sh4869221b/bloodcue-core/blob/344cef58bac0c82dd4eaae15f57783f8858b3c2d/docs/NUCBOX.md) · [利用条件](LICENSE.md) · [第三者表記](NOTICES.md) · [BloodCue Local](https://github.com/sh4869221b/bloodcue-local)
