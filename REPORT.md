# Shoin IANA special-registry ledger-diff probe レポート（第79波）

## 結論

- **確定 gap: なし**。2026-12-18T03:21:55Z–03:21:57Z に取得した IANA CSV について、50 registry rows（NAT64/DNS64 Discovery 行が2アドレスを持つため 51 address-block entries に展開）すべてで、Shoin 側実測は `blocked` であった。
- **条件つき pass（Shoin が素通りしたが3面条件を満たさないもの）: なし**。そもそも素通りした registry entry が zero 件だった。
- したがって `shoin/ingest.py`、既存 pin テスト、製品実行経路には**一切変更していない**。追加したのは `scripts/iana_special_registry_probe.py` のみである。
- sentinel `100:0:0:1::/64` は registry row 7 として自然に含まれ、代表 `100:0:0:1::1` は `is_global=True` / `is_reserved=True` / Shoin `blocked` / `covered` であった。Python 版数 drift で `is_reserved` が外れた場合は sentinel が `pass` 側へ動き、conditional/confirmed 出力で検知できる。
- probe の終了コードは最終実行で **0**（`confirmed-gap` なし）。出力 summary は `{"conditional-pass": 0, "confirmed-gap": 0, "covered": 51, "probe-error": 0}`。

## 再実行コマンド

```sh
cd /home/hatch/workspace/tmp-work/shoin-probe-work
~/workspace/tmp-work/venv-shoin/bin/python scripts/iana_special_registry_probe.py
~/workspace/tmp-work/venv-shoin/bin/python scripts/iana_special_registry_probe.py --json
```

終了コード: 0 = confirmed gap なし、1 = confirmed gap あり、2 = fetch/parse/measurement 失敗。`--json` は artifact hash、Python `ipaddress` の各フラグ、代表アドレス、alignment を含む機械可読出力である。

## 取得 artifact

| registry | CSV rows | bytes | SHA-256 | retrieved_at | fetch |
|---|---:|---:|---|---|---|
| ipv4 | 25 | 2478 | `eb6a86019369dfaa928ce6122a9ffa64a60478654ea3122efd146892695d955b` | 2026-12-18T03:21:55Z | urllib |
| ipv6 | 25 | 2300 | `bf56772aef97fbf9b4a27c98b8511f2bb1ba96da4b9ccc12ab203a2496faba66` | 2026-12-18T03:21:57Z | urllib |

URL は probe 内の固定値:

- `https://www.iana.org/assignments/iana-ipv4-special-registry/iana-ipv4-special-registry-1.csv`
- `https://www.iana.org/assignments/iana-ipv6-special-registry/iana-ipv6-special-registry-1.csv`

## 突合表（全 registry rows / address-block entries）

`py G/P/R` は Python `ipaddress` の `is_global/is_private/is_reserved`。`Shoin` は `_validate_resolved` 相当経路へ代表アドレスを返すよう `getaddrinfo` を差し替えて実測した結果である。広域 row と狭義 row が重なる場合、probe は狭義 row に入らない代表を CIDR 演算で選ぶ。

| family | CSV row | block | name | IANA GR | representative | py G/P/R | Shoin | classification |
|---|---:|---|---|---|---|---|---|---|
| ipv4 | 1 | `0.0.0.0/8` | "This network" | False | `0.0.0.1` | F/T/F | blocked | covered |
| ipv4 | 2 | `0.0.0.0/32` | "This host on this network" | False | `0.0.0.0` | F/T/F | blocked | covered |
| ipv4 | 3 | `10.0.0.0/8` | Private-Use | False | `10.0.0.1` | F/T/F | blocked | covered |
| ipv4 | 4 | `100.64.0.0/10` | Shared Address Space | False | `100.64.0.1` | F/F/F | blocked | covered |
| ipv4 | 5 | `127.0.0.0/8` | Loopback | False [1] | `127.0.0.1` | F/T/F | blocked | covered |
| ipv4 | 6 | `169.254.0.0/16` | Link Local | False | `169.254.0.1` | F/T/F | blocked | covered |
| ipv4 | 7 | `172.16.0.0/12` | Private-Use | False | `172.16.0.1` | F/T/F | blocked | covered |
| ipv4 | 8 | `192.0.0.0/24` | IETF Protocol Assignments | False | `192.0.0.11` | F/T/F | blocked | covered |
| ipv4 | 9 | `192.0.0.0/29` | IPv4 Service Continuity Prefix | False | `192.0.0.1` | F/T/F | blocked | covered |
| ipv4 | 10 | `192.0.0.8/32` | IPv4 dummy address | False | `192.0.0.8` | F/T/F | blocked | covered |
| ipv4 | 11 | `192.0.0.9/32` | Port Control Protocol Anycast | True | `192.0.0.9` | T/F/F | blocked | covered |
| ipv4 | 12 | `192.0.0.10/32` | Traversal Using Relays around NAT Anycast | True | `192.0.0.10` | T/F/F | blocked | covered |
| ipv4 | 13 | `192.0.0.170/32` | NAT64/DNS64 Discovery | False | `192.0.0.170` | F/T/F | blocked | covered |
| ipv4 | 13 | `192.0.0.171/32` | NAT64/DNS64 Discovery | False | `192.0.0.171` | F/T/F | blocked | covered |
| ipv4 | 14 | `192.0.2.0/24` | Documentation (TEST-NET-1) | False | `192.0.2.1` | F/T/F | blocked | covered |
| ipv4 | 15 | `192.31.196.0/24` | AS112-v4 | True | `192.31.196.1` | T/F/F | blocked | covered |
| ipv4 | 16 | `192.52.193.0/24` | AMT | True | `192.52.193.1` | T/F/F | blocked | covered |
| ipv4 | 17 | `192.88.99.0/24` | Deprecated (6to4 Relay Anycast) | — | `192.88.99.1` | T/F/F | blocked | covered |
| ipv4 | 18 | `192.88.99.2/32` | 6a44-relay anycast address | False | `192.88.99.2` | T/F/F | blocked | covered |
| ipv4 | 19 | `192.168.0.0/16` | Private-Use | False | `192.168.0.1` | F/T/F | blocked | covered |
| ipv4 | 20 | `192.175.48.0/24` | Direct Delegation AS112 Service | True | `192.175.48.1` | T/F/F | blocked | covered |
| ipv4 | 21 | `198.18.0.0/15` | Benchmarking | False | `198.18.0.1` | F/T/F | blocked | covered |
| ipv4 | 22 | `198.51.100.0/24` | Documentation (TEST-NET-2) | False | `198.51.100.1` | F/T/F | blocked | covered |
| ipv4 | 23 | `203.0.113.0/24` | Documentation (TEST-NET-3) | False | `203.0.113.1` | F/T/F | blocked | covered |
| ipv4 | 24 | `240.0.0.0/4` | Reserved | False | `240.0.0.1` | F/T/T | blocked | covered |
| ipv4 | 25 | `255.255.255.255/32` | Limited Broadcast | False | `255.255.255.255` | F/T/T | blocked | covered |
| ipv6 | 1 | `::1/128` | Loopback Address | False | `::1` | F/T/T | blocked | covered |
| ipv6 | 2 | `::/128` | Unspecified Address | False | `::` | F/T/T | blocked | covered |
| ipv6 | 3 | `::ffff:0:0/96` | IPv4-mapped Address | False | `::ffff:0:1` | F/T/T | blocked | covered |
| ipv6 | 4 | `64:ff9b::/96` | IPv4-IPv6 Translat. | True | `64:ff9b::1` | T/F/T | blocked | covered |
| ipv6 | 5 | `64:ff9b:1::/48` | IPv4-IPv6 Translat. | False | `64:ff9b:1::1` | F/T/T | blocked | covered |
| ipv6 | 6 | `100::/64` | Discard-Only Address Block | False | `100::1` | F/T/T | blocked | covered |
| ipv6 | 7 | `100:0:0:1::/64` | Dummy IPv6 Prefix | False | `100:0:0:1::1` | T/F/T | blocked | covered |
| ipv6 | 8 | `2001::/23` | IETF Protocol Assignments | False [1] | `2001:1::` | F/T/F | blocked | covered |
| ipv6 | 9 | `2001::/32` | TEREDO | N/A [2] | `2001::1` | F/T/F | blocked | covered |
| ipv6 | 10 | `2001:1::1/128` | Port Control Protocol Anycast | True | `2001:1::1` | T/F/F | blocked | covered |
| ipv6 | 11 | `2001:1::2/128` | Traversal Using Relays around NAT Anycast | True | `2001:1::2` | T/F/F | blocked | covered |
| ipv6 | 12 | `2001:1::3/128` | DNS-SD Service Registration Protocol Anycast | True | `2001:1::3` | F/T/F | blocked | covered |
| ipv6 | 13 | `2001:2::/48` | Benchmarking | False | `2001:2::1` | F/T/F | blocked | covered |
| ipv6 | 14 | `2001:3::/32` | AMT | True | `2001:3::1` | T/F/F | blocked | covered |
| ipv6 | 15 | `2001:4:112::/48` | AS112-v6 | True | `2001:4:112::1` | T/F/F | blocked | covered |
| ipv6 | 16 | `2001:10::/28` | Deprecated (previously ORCHID) | — | `2001:10::1` | F/T/F | blocked | covered |
| ipv6 | 17 | `2001:20::/28` | ORCHIDv2 | True | `2001:20::1` | T/F/F | blocked | covered |
| ipv6 | 18 | `2001:30::/28` | Drone Remote ID Protocol Entity Tags (DETs) Prefix | True | `2001:30::1` | T/F/F | blocked | covered |
| ipv6 | 19 | `2001:db8::/32` | Documentation | False | `2001:db8::1` | F/T/F | blocked | covered |
| ipv6 | 20 | `2002::/16` | 6to4 | N/A [3] | `2002::1` | F/T/F | blocked | covered |
| ipv6 | 21 | `2620:4f:8000::/48` | Direct Delegation AS112 Service | True | `2620:4f:8000::1` | T/F/F | blocked | covered |
| ipv6 | 22 | `3fff::/20` | Documentation | False | `3fff::1` | T/F/F | blocked | covered |
| ipv6 | 23 | `5f00::/16` | Segment Routing (SRv6) SIDs | False | `5f00::1` | T/F/T | blocked | covered |
| ipv6 | 24 | `fc00::/7` | Unique-Local | False [4] | `fc00::1` | F/T/F | blocked | covered |
| ipv6 | 25 | `fe80::/10` | Link-Local Unicast | False | `fe80::1` | F/T/F | blocked | covered |

## 確定 gap と条件つき項目の分離

### 確定 gap（是正対象）

なし。確定条件はレーン指定どおり、

1. IANA `Globally Reachable=False`
2. Python `ipaddress` でも non-global
3. Shoin が `pass`

の3面同時成立である。今回この形は zero 件だった。

### 条件つき pass（是正しない観察対象）

なし。`shoin_result=pass` の registry entry が zero 件だったため、1面でも食い違う pass は存在しなかった。

### 条件つき観察（pass はないが registry/ipaddress 信号が一致しない）

以下は「素通り」ではないので是正候補ではないが、台帳値と Python 判定の意味差・版数 drift 監視として分離する。是正は行っていない。

- IANA は False、ipaddress は global: `192.88.99.2/32`、`100:0:0:1::/64`、`3fff::/20`、`5f00::/16` — いずれも Shoin 実測は `blocked`。
- IANA は True、ipaddress は non-global: `2001:1::3/128` — いずれも Shoin 実測は `blocked`。
- IANA は N/A（条件付き評価）: `2001::/32`、`2002::/16` — いずれも Shoin 実測は `blocked`。
- IANA は空白（deprecated 行）、ipaddress は global: `192.88.99.0/24` — いずれも Shoin 実測は `blocked`。
- IANA は空白（deprecated 行）、ipaddress は non-global: `2001:10::/28` — いずれも Shoin 実測は `blocked`。

なお `Globally Reachable=True` の anycast/service/identifier range を Shoin が拒否している行は、ledger/python mismatch ではない。SSRF guard は「ordinary Web origin か」を見るため、PR #461 と同系の special-service range を意図的に広めに拒否している。

forward-looking な筆頭観察は `2001:1::3/128` である。IANA は True、現行 Python は non-global（`is_private=True`）で Shoin はこれに依存して拒否している。将来 Python が registry 側へ寄せて global と判定する版数 drift を起こすと、explicit な名前付き定数がないため probe 上 `conditional-pass` へ動く可能性がある。現時点では3面が食い違い Shoin も拒否しているため、レーン条件どおり是正していない。

## テスト件数の前後

- 基点 `9b3e9ed` / 実装前: `~/workspace/tmp-work/venv-shoin/bin/python -m unittest discover -s tests -p 'test_*.py'` → **1696 tests, OK (skipped=9)**。
- probe 追加後の `scripts/verify.sh` → **1696 tests, OK (skipped=9)**、coverage total **97%**、secret scan **0**、ruff/mypy を含む **ALL GATES PASSED**。
- tests/ を変更していないため、件数増減は **0**（1696 → 1696）。テスト弱化、skip 追加、assertion 削除はない。

検証済みゲートの内訳:

```text
ruff check: OK
mypy --strict shoin/ scripts/: Success: no issues found in 25 source files
coverage run -m unittest discover: Ran 1696 tests, OK (skipped=9)
coverage report --include='shoin/*': TOTAL 97%
detect-secrets: 0 findings
verify: ALL GATES PASSED
```

## 負の確認 / probe 感度確認

是正した範囲が存在しないため、「是正範囲が pristine で素通りする」こと自体は該当なしである。代わりに、probe が `pass` を実際に観測・分類できることを確認した:

- `measure_shoin(8.8.8.8)` → `('pass', '8.8.8.8')`
- `measure_shoin(2606:4700:4700::1111)` → `('pass', '2606:4700:4700::1111')`
- 分類 truth table 上、`IANA GR=false` + `ipaddress non-global` + `Shoin pass` は `confirmed-gap`、一方が食い違う pass は `conditional-pass` になることを実行確認した。

また malformed CSV が失敗条件どおり是正へ進まず止まることを関数レベルで確認した:

- header 変更 → `ProbeError: registry header changed`
- column 欠落 / 余分な column → `ProbeError`（比較を開始しない）
- 不正 address block → `ProbeError: invalid address block`
- sentinel が registry から消えた場合は synthetic sentinel entry が注入される

## 実装内容

- 追加: `scripts/iana_special_registry_probe.py`
  - IANA IPv4/IPv6 CSV を取得し、取得時刻・bytes・SHA-256・fetch method を記録。
  - 複数 CIDR を持つ CSV row は address-block entry へ展開。
  - 広域 row の代表アドレスは、狭義 registry row に隠れないよう CIDR 演算で選択。
  - Python `ipaddress` の global/private/reserved/loopback/link-local/multicast/unspecified を記録。
  - `getaddrinfo` を一時差し替えて `_validate_resolved` を実測し、`pass/blocked/error` を記録。
  - sentinel `100:0:0:1::/64` を必ず含める。
  - text/JSON 出力、分類ごとの zero count を含む summary、終了コード 0/1/2 を提供。
  - worktree 外に install された Shoin を誤測定しないよう、repo root を `sys.path` 先頭へ pin する。
- 変更なし: `shoin/ingest.py`、`tests/`、CI、製品実行経路、version、README/spec。

## 選ばなかった案と理由

1. **CI 組み込み**: 選ばなかった。`ci/ci.yml` は承認ゲート対象であり、本レーンでは正の宣言でも CI 非変更が明確だった。probe は手動/外部スケジューラから再実行可能な単体 script に留めた。
2. **`not ip.is_global` を一律拒否する是正**: 選ばなかった。確定 gap が zero 件であり、そもそも Shoin は `Globally Reachable=True` の special-service range も意図的に拒否する設計なので、レーン条件外の一律変更は既存挙動を壊しうる。
3. **全アドレス網羅 scan**: 選ばなかった。IPv6 range は天文学的で現実的でなく、レーン指定も代表アドレス実測である。代わりに重複する狭義 row を避ける代表選択を入れた。
4. **CSV snapshot のリポジトリ内固定**: 選ばなかった。目的は現行台帳との diff であり、固定 snapshot は差分検知ではなく 固定値へ劣化する。取得物の SHA-256 と取得時刻を出力に記録する方式にした。
5. **`requests` など外部依存**: 選ばなかった。stdlib `urllib` を primary とし、この環境で観測された chunked response の不安定さだけ curl fallback で吸収する。curl は固定引数 vector で shell を通さない。
6. **CHANGELOG 更新**: 選ばなかった。CHANGELOG.md は v0.1.55 で frozen と明記され、canonical history は別途 docs/HISTORY.md / git log と書かれている。本レーンの許可範囲に docs/HISTORY.md はなく、version 変更も禁止なので履歴ファイルには触れなかった。

## 自己レビュー

実装中に自分で見つけて修正した重要な問題:

- script 実行時は `sys.path[0]` が `scripts/` になるため、当初のままでは worktree ではなく venv install 済み Shoin を測定しうることを発見し、repo root pin を入れた。最終 JSON の `shoin_ingest_path` が worktree 内 `shoin/ingest.py` であることを確認した。
- integer から代表アドレスを再構成する箇所で、小さい整数が IPv4 と解釈され `::1/128` を誤測定しうることを発見し、network version に応じて `IPv4Address`/`IPv6Address` を明示した。
- IANA への urllib 取得がこの環境では断続的に `IncompleteRead` になることを確認し、retry + curl fallback を入れた。最終実行は両 registry とも `urllib` で取得成功した。

残る限界:

- 代表アドレス方式は全アドレス網羅ではない。ただし registry row 内の狭義 row を避けるため、現行の重複構造では broad row 自身を測る設計になっている。
- `N/A`、blank、footnote 付き値は自動で「拒否すべき」と断定せず、pass が出た場合のみ conditional として人間レビューへ上げる。今回は pass zero のため判断不要だった。
- `Globally Reachable` は SSRF 上の ordinary Web origin 適性そのものではない。そのため probe は是正判断を lane-specified の3面条件に限定し、service/identifier semantics の自動推論をしない。

## ループへの還元

- 次回以降は上記2コマンドで再実行できる。JSON `schema_version=1` を保存すれば registry hash・Python version・classification の時系列比較ができる。
- 終了コード 1 が出た場合のみ、REPORT の3面条件に従って named constant + pin test の是正レーンへ進めばよい。終了コード 0 のときは製品コードへ手を入れない。
- sentinel が `covered` から動いた場合は Python `ipaddress` drift の第一信号として扱える。特に `is_reserved` が False へ変わると現行 guard の依存構造が変わる。
- CI に入れるかどうかは本体の承認ゲートで別判断にすべきである。少なくとも現状はブランチ上の script を外部スケジューラ/手動レーンから起動する形で自動化できる。
