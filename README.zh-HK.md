<img src="custom_components/hkpublictransport/brand/icon@2x.png" width="128" alt="HK Public Transport icon">

# HK Public Transport

Home Assistant 自定義整合，為九巴／龍運（KMB / LWB）、城巴（Citybus）同新大嶼山巴士（NLB）提供 **實時巴士到站時間 sensor**，使用各公司嘅官方開放數據 API（唔使 API key）。

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/v/release/Wereling1992/hkpublictransport)](https://github.com/Wereling1992/hkpublictransport/releases)
[![License](https://img.shields.io/github/license/Wereling1992/hkpublictransport.svg)](LICENSE)

- **數據源**：KMB/LWB、城巴同 NLB 嘅官方 API（經 data.gov.hk / etabus）
- **最低 Home Assistant 版本**：2024.1

English documentation: [README.md](README.md).

## 功能

- **實時到站時間**：sensor 狀態係距離下一班車嘅分鐘數；attributes 仲有之後三班車嘅詳細資料。
- **兩種新增方法**：輸入巴士路線號碼，或者用站名關鍵字／車站 ID 搜尋車站。
- **每條路線一個 device**：同一條路線上你監察嘅所有車站都會歸入同一個 device（例如 *HK Bus CTB 969*）。
- **每個站獨立更新間隔**：每個項目 30–300 秒（預設 50），隨時喺 UI 度改。
- **揀站有資訊提示**：搜尋結果會顯示巴士公司同停靠嗰個站嘅路線，同名車站好易分得到。
- **API 出事都頂得住**：某間公司 API 失敗時，sensor 會繼續顯示最後一次正常數據幾分鐘先至變 unavailable。

## 支援嘅巴士公司

| 巴士公司 | API |
|---|---|
| **九巴／龍運（KMB / LWB）** | data.etabus.gov.hk |
| **城巴（CTB）** | rt.data.gov.hk |
| **新大嶼山巴士（NLB）** | rt.data.gov.hk |

備註：

- **龍運（LWB）** 路線由官方九巴 API 提供，而 API 一律將公司報做 `KMB`，所以龍運路線會顯示喺 `KMB` 名下，但監察方式完全一樣。
- **城巴**冇站名搜尋或者「車站路線」API。要加城巴車站，先用佢個 6 位數字車站 ID 搜尋，再輸入路線號碼。按路線新增就所有公司都用到。
- 最壞情況（上游數據暫時被封鎖）下，揀站清單入面嘅車站名稱可能會顯示做車站 ID；監察功能照常運作。

## 安裝

### HACS（推薦）

1. 開 **HACS** → **Integrations**
2. 撳右上面三點（⋮）→ **Custom repositories**
3. 加入以下 repo，類別揀 **Integration**：
   ```
   https://github.com/Wereling1992/hkpublictransport
   ```
4. 搜尋 **HK Public Transport** 下載
5. 重啟 Home Assistant
6. 去「設定 → 裝置與服務 → 新增整合」搜尋 **HK Public Transport**

### 手動安裝

1. 下載最新 [Release](https://github.com/Wereling1992/hkpublictransport/releases)
2. 將 `custom_components/hkpublictransport` 資料夾複製到 Home Assistant 嘅 `config/custom_components/` 目錄
3. 重啟 Home Assistant
4. 喺 UI 加入整合

## 設定

### 按路線新增

1. 新增整合 → **HK Public Transport**
2. 揀 **Add by Bus Route**
3. 輸入路線號碼（例如 `72X`、`1A`、`A41`、`962X`、`969`）
4. 揀啱方向／服務類型
5. 揀想監察嘅車站

### 按車站新增

1. 新增整合 → **HK Public Transport**
2. 揀 **Add by Bus Stop**
3. 輸入英文站名關鍵字（例如 `Tsuen Wan`）或者車站 ID
4. 喺相符清單揀車站（清單會顯示巴士公司，KMB/LWB 同 NLB 仲會顯示停靠嗰個站嘅路線）
5. KMB/LWB 同 NLB：揀經過嗰個站嘅路線同方向
6. 城巴：輸入停靠嗰個站嘅路線號碼

英文名稱相同嘅車站（例如碼頭嘅上車點同落車點）會標示做 `boarding point`／`alighting point`。同一條路線有多個服務變體時（例如九巴 `98D`），清單會顯示總站同類型編號等你可以分辨，entity 名稱亦會加 `· type N` 後綴。

每個選擇清單都有 `← Back` 可以返回上一步。

## 選項

每個監察緊嘅車站都有自己嘅設定頁：

**設定 → 裝置與服務 → HK Public Transport → 設定（Configure）→ 輪詢間隔（秒）**

允許範圍係 30–300 秒（預設 50）。改完會重新載入該項目，新間隔即時生效。

## 感測器

- **狀態**：距離下一班車嘅分鐘數
- **Entity 名稱**：車站＋目的地，例如 `Central (Causeway Bay)`
- **Device**：每間公司每條路線一個，例如 *HK Bus CTB 969*

## 屬性

| 屬性 | 意思 |
|---|---|
| `route` | 路線號碼 |
| `operator` | 巴士公司代碼：`KMB`、`CTB` 或 `NLB` |
| `direction` | 路線方向（KMB/LWB 同城巴係 `O` 去程／`I` 回程；NLB 就用佢內部路線 ID） |
| `service_type` | 九巴服務類型編號 |
| `destination` | 所選方向嘅目的地 |
| `stop_id` | 巴士公司嘅車站 ID |
| `stop_name` | 巴士公司公佈嘅車站名稱 |
| `stop_seq` | 車站喺路線上嘅位置（由 1 開始） |
| `next_arrival` / `second_arrival` / `third_arrival` | 未來三班車嘅到站時間（ISO 8601） |
| `upcoming_arrivals` | 未來班次清單，最多五班（`eta`、`minutes_away`、`destination`、`is_scheduled`、`remark`） |
| `status_reason` | `ok`、`no_service`、`cached`、`api_error` 或 `api_timeout` |
| `data_source` | `live`（實時）或 `cache`（快取） |
| `is_scheduled` | `true` 表示下一班係時間表編定班次而唔係實時數據 |
| `remark` | 巴士公司對下一班車嘅備註（例如 `Scheduled bus`） |
| `last_updated` | 最後一次成功更新嘅時間（ISO 8601） |

## 自動化範例

下一班車 5 分鐘內到就發通知（entity ID 換做你自己個 sensor）：

```yaml
automation:
  - alias: "巴士即將到站"
    trigger:
      - platform: numeric_state
        entity_id: sensor.hk_bus_ctb_969_central_causeway_bay  # 你的到站時間 sensor
        below: 6  # 狀態係分鐘數；5 或以下時觸發
    action:
      - service: notify.notify
        data:
          message: "你的巴士將於 5 分鐘內到站"
```

## 故障排除

檢查 `status_reason` attribute：

| `status_reason` | 意思 |
|---|---|
| `ok` | 實時數據 |
| `no_service` | 冇即將開出嘅班次（例如服務時間以外） |
| `cached` | 巴士公司 API 失敗；暫時顯示最後一次正常數據 |
| `api_error` / `api_timeout` | 連唔到巴士公司 API |

- **Sensor 係 `unknown`**：而家冇即將到站嘅班次（深夜出現 `no_service` 屬正常）。
- **Sensor 係 `unavailable`**：API 失敗而且冇最近數據可以用，下次成功更新會自動恢復。
- **揀錯站或者路線**：刪除該項目再重新加入；站名含糊嘅話用車站 ID 搜尋。

啟用整合 debug logging：

```yaml
logger:
  default: info
  logs:
    custom_components.hkpublictransport: debug
```

## 數據源

透過 data.gov.hk / etabus 提供嘅官方開放數據 API，唔使 API key：

- KMB / LWB: `https://data.etabus.gov.hk/v1/transport/kmb/...`
- Citybus: `https://rt.data.gov.hk/v2/transport/citybus/...`
- NLB: `https://rt.data.gov.hk/v2/transport/nlb/...`

## 開發

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/pytest -q
.venv/bin/ruff check .
```

CI 喺 Python 3.13 同 3.14 上行 pytest，另外喺 Python 3.12 對住 Home Assistant 2024.1 測試，再加 Home Assistant `hassfest` 驗證同 HACS action。

## 授權

MIT，見 [LICENSE](LICENSE)。

> 本整合同九巴、城巴及新大嶼山巴士並無關聯，數據由各巴士公司透過 data.gov.hk 提供。
