# BloodCue Stream

**開発版 0.1.0-dev** ・ [Windows CI](https://github.com/sh4869221b/bloodcue-stream/actions/workflows/windows.yml) ・ [機能対照表](docs/PARITY.md) ・ [ビルド](docs/BUILD.md)

ニコニコ動画を検索して視聴する Windows x64 プレイヤーです。検索、一覧、サムネイル、映像、音声、コメント、設定は Blood のネイティブ実装です。

![Stream の合成検索と再生画面](https://raw.githubusercontent.com/sh4869221b/bloodcue-core/083fa510211e4a11a58bb8d6ce61c7103bbcbcf9/docs/screenshots/catalog-search-tags-sort.png)

`Ctrl+O` で語句・タグ・動画 ID・公式 URL を入力します。行をダブルクリックするか Enter で視聴します。投稿者、シリーズ、マイリスト、視聴履歴、画質選択と再接続にも対応します。`Ctrl+L` で一覧、`C` で弾幕表示を切り替えます。

`delivery` は視聴許可の応答と HLS の参照先を検査します。`source/relay` はセッション単位のループバックで Media Foundation にデータを供給します。対応する配信形式と正規の視聴権限が必要です。他のプレイヤーや隠しブラウザーを起動する経路はありません。保存先は `%LOCALAPPDATA%\BloodCueStream` です。

## 試用

未署名の開発版です。Windows 10 / 11 x64、AVX2、Media Foundation、Direct3D 11 と音声出力を使います。WebView2 は利用者が明示的に公式ログインを開いたときだけ必要です。認証済みセッションの再利用には Windows のユーザー保護を使用します。

[検証範囲](https://github.com/sh4869221b/bloodcue-core/blob/083fa510211e4a11a58bb8d6ce61c7103bbcbcf9/docs/VERIFICATION.md) を確認し、別の検証用フォルダーへ展開します。PowerShell で次を実行すると、既存の保存先を使わずに 16 秒の合成デモを試せます。あらかじめ音量を下げてください。

~~~powershell
$trial = Join-Path $env:LOCALAPPDATA ('BloodCue-Trial-Stream-' + [guid]::NewGuid().ToString('N'))
.\BloodCueStream.exe --profile-dir $trial --demo
~~~

## 開発

[BloodCue Core](https://github.com/sh4869221b/bloodcue-core/blob/083fa510211e4a11a58bb8d6ce61c7103bbcbcf9/README.md) の `083fa510211e4a11a58bb8d6ce61c7103bbcbcf9` をサブモジュールとして固定しています。両製品が共通の再生経路、音程保持、UI、テーマ、コメント管理と認証処理を使います。Blood 0.0.23 と Zig 0.14.1 でビルドします。実環境でのログイン、実配信・過去コメント、聴感、IME、実際のごみ箱の動作は自動検査の保証外です。

[操作ガイド](https://github.com/sh4869221b/bloodcue-core/blob/083fa510211e4a11a58bb8d6ce61c7103bbcbcf9/GUIDE.md) · [設計](https://github.com/sh4869221b/bloodcue-core/blob/083fa510211e4a11a58bb8d6ce61c7103bbcbcf9/docs/BLOOD.md) · [実機確認票](https://github.com/sh4869221b/bloodcue-core/blob/083fa510211e4a11a58bb8d6ce61c7103bbcbcf9/docs/NUCBOX.md) · [利用条件](LICENSE.md) · [第三者表記](NOTICES.md) · [BloodCue Local](https://github.com/sh4869221b/bloodcue-local)
