# master-checker

検出だけして勝手に直さない・自動化の前に土台を整える。master-checker は、請求・連携・集計などの自動化を動かす前に、CSVマスタに潜む重複、空欄、表記ゆれ、型の崩れをまとめて見つけるための小さなCLIです。修正判断は人間に残し、ツールは問題箇所を壊さず報告することに徹します。

![demo](demo.png)

## 何を解決するか

顧客マスタや商品マスタが汚れていると、API連携、請求自動化、メール配信、集計処理は途中で止まりやすくなります。master-checker は高コストな処理を始める前にCSV全体を検査し、問題をERROR/WARN/INFOに分けて表示します。

外部依存はありません。Python 3.9+ の標準ライブラリだけで動きます。

## 使い方

```bash
python check.py <CSVパス> [オプション]
```

主なオプション:

| オプション | 内容 |
|---|---|
| `--key COL[,COL...]` | 主キーとして重複を見るカラム名 |
| `--required COL[,COL...]` | 空欄を許さない必須カラム名 |
| `--encoding ENC` | 文字コードを明示 |
| `--json` | JSONで標準出力 |
| `--report PATH` | Markdownレポートを書き出し |
| `--quiet` | INFOを表示しない |

終了コード:

| 終了コード | 意味 |
|---:|---|
| `0` | WARNのみ、または問題なし |
| `1` | ERRORあり |
| `2` | 引数または読込エラー |

## 検査項目

| code | level | 内容 |
|---|---|---|
| `ENCODING` | INFO | 自動判定した文字コード |
| `EMPTY_REQUIRED` | ERROR | `--required` 指定カラムの空欄 |
| `DUP_KEY` | ERROR | `--key` 指定カラムの重複 |
| `DUP_ROW` | WARN | 全列が完全一致する行 |
| `LEADING_TRAILING_SPACE` | WARN | セル前後の空白 |
| `MIXED_WIDTH` | WARN | 同一カラム内の全角/半角英数字混在 |
| `COMPANY_SUFFIX_VARIANT` | WARN | `株式会社`、`(株)`、`（株）`、`㈱` の混在 |
| `TYPE_MISMATCH_DATE` | WARN | 日付らしいカラムに混じった非日付値 |
| `TYPE_MISMATCH_NUMBER` | WARN | 数値らしいカラムに混じった非数値値 |
| `CODE_LENGTH_UNEVEN` | WARN | 郵便番号・電話番号・コードらしいカラムの桁数ばらつき |
| `EMPTY_COLUMN` | INFO | 全行が空のカラム |
| `BLANK_ROW` | INFO | 全セルが空の行 |

## サンプル実行

```bash
python check.py sample/customers_dirty.csv --key 顧客ID --required メールアドレス
```

出力例:

```text
master-checker: customers_dirty.csv (cp932 / 12 rows / 10 columns)

[ERROR] DUP_KEY: 2 (顧客ID)
  - 4 row / 顧客ID: duplicate key at rows 4, 5 sample='C003'
  - 10 row / 顧客ID: duplicate key at rows 10, 11 sample='C008'

[ERROR] EMPTY_REQUIRED: 2 (メールアドレス)
  - 3 row / メールアドレス: required column is empty
  - 12 row / メールアドレス: required column is empty

Summary: ERROR 4 / WARN 7 / INFO 3
Result: Resolve ERROR before automation (exit=1)
```

Markdownレポート:

```bash
python check.py sample/customers_dirty.csv --key 顧客ID --required メールアドレス --report report.md
```

JSON:

```bash
python check.py sample/customers_dirty.csv --json
```

## 方針

master-checker は検出専用です。自動修正や正規化済みCSVの書き出しはしません。将来 `--fix` を別機能として検討する余地はありますが、まずは自動化の入力になるマスタを人間が確認できる状態にすることを優先します。

Excelファイルは直接読みません。必要な場合はCSVに書き出してから実行してください。
