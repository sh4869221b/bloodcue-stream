# Stream の機能と共通仕様

[機能対照表の全文](https://github.com/sh4869221b/bloodcue-core/blob/b0dfc7ac7f72e69016dcf069faaa7d29c689bce8/docs/PARITY.md) は実際に固定した Core と同じコミットです。Niconeon と Desktop MyGo の各挙動、採用した契約と異なる理由をまとめています。[実装の担当範囲](https://github.com/sh4869221b/bloodcue-core/blob/b0dfc7ac7f72e69016dcf069faaa7d29c689bce8/docs/BLOOD.md) と [関連 Issue](https://github.com/sh4869221b/bloodcue-core/blob/b0dfc7ac7f72e69016dcf069faaa7d29c689bce8/docs/ISSUES.md) も参照してください。

| 操作 | 両アプリの動作 |
| --- | --- |
| Space、Home、← / →、Ctrl+↑ / ↓ | 再生・停止、先頭、5 秒戻す・進める、映像にフォーカスがあるときの 2 倍・等速。入力欄や一覧は独自のキーを優先 |
| 音声・速度 | WSOLA で音程を維持。音声初期化や速度変更が失敗しても直前の適用値と保存値を保つ |
| 描画方式 | 既定は D3D11。対応する H.264 では D3D12（実験版）を選択可能。変更は再起動後に反映し、非対応時は D3D11 に自動切替 |
| C、Ctrl+L、Ctrl+I | 弾幕の表示、コメント一覧、概要。手動で一覧を読むと追従停止。現在位置に一度戻る操作と追従再開を区別。行からシーク可能 |
| NG とヒートマップ | 匿名 ID は動画単位で照合。一覧・弾幕・密度に同じ NG を適用。弾幕を隠しても一覧と密度は維持 |
| コメント取得 | 再生時の動画情報を同じ動画とログイン状態に限り一度再利用。確認済みログインを優先し、未ログインと失効時は公開分。認証済みの現在コメントは表示専用。公開キャッシュ・通常履歴と保護した過去分を分離 |
| 設定と認証 | OS 追従、ライト、ダーク、ハイコントラスト、動き軽減。WebView2 は明示的なログイン時だけ。定期的な認証確認は行わない |
| 入力元の違い | Local はファイルとフォルダー、Stream は検索と正規の配信許可。ファイルの削除は Local に限る |

Stream は自己の非公開一覧を失効時に破棄します。期限切れに見えても、一般の 403、通信障害、視聴許可の拒否はログイン失効の根拠になりません。配信の失効は視聴権限を再確認して再接続します。

両アプリとも [共通検査](https://github.com/sh4869221b/bloodcue-core/blob/b0dfc7ac7f72e69016dcf069faaa7d29c689bce8/tests/shared/contract.blood) と [認証の境界検査](https://github.com/sh4869221b/bloodcue-core/blob/b0dfc7ac7f72e69016dcf069faaa7d29c689bce8/tests/official-page.test.mjs) を実行します。
