# 6S2P-Thermal-BMS-Data-Acquisition
Synchronized multi-modal data acquisition pipeline integrating HIKMICRO ISAPI thermal imaging (radiometric JPEG/BIN + zone temperatures) and DALY BMS UART telemetry for 6S2P/20S battery packs.
# Battery Thermal & BMS Multimodal Data Acquisition Pipeline

Synchronized multi-modal data acquisition, simulation, and performance visualization pipeline for **6S2P and 20S Lithium-ion/LiPo battery packs**. This project integrates **HIKMICRO ISAPI thermal imaging** (zone max temperatures, radiometric JPEG, and raw binary data) with **DALY BMS UART telemetry** in real time.

## Key Engineering Highlights
- **Concurrent Multi-Modal Logging (`ThreadPoolExecutor`):** Parallel polling of HTTP Digest-authenticated ISAPI endpoints and serial UART BMS frames to achieve synchronized cell-level electrical and thermal time-series logging.
- **6S2P Cell-to-Group Mapping:** Maps 12 individual physical cell thermal ROIs (`IR_ID01`–`IR_ID12`) to 6 series BMS voltage channels (`Group_01`–`Group_06`), automatically computing parallel-pair thermal deltas (`Pair_Delta_T_C`) and operating states (`Charge` / `Discharge` / `Rest`).
- **Data Integrity & Experiment Traceability:** Logs per-channel reception timestamps, acquisition latency, communication health flags (`BMS_OK`, `ROI_OK`, `Image_OK`), and experiment configuration snapshots (`metadata.json`).
- **Simulation & Automated KPI Reporting:** Includes a CC-CV charging curve synthesizer (`kkk.py`) and automated spec-verification dashboard generator (`grape_make.py`) for energy efficiency, dynamic load voltage drop, and 100-cycle capacity retention.

## Repository Structure

| Script | Category | Description |
| :--- | :--- | :--- |
| `project_final_261129.py` | **Core Pipeline** | Integrated 6S2P logger combining 12-zone IR, radiometric JPEG/BIN, 6-group DALY BMS UART, and `metadata.json` export |
| `final_data_code_261124.py` | **Core Pipeline** | Integrated 20S logger synchronizing 20-zone IR, radiometric images, and 20-cell DALY BMS telemetry |
| `6S2P_1.py` | Thermal Logger | Standalone 1Hz 6-zone IR temperature and radiometric JPEG logger for 6S2P top-view monitoring |
| `temp_csv_img_test.py` | Thermal Logger | 20-zone ISAPI temperature logger with multipart radiometric JPEG/BIN parser |
| `temp_test.py` | Thermal Logger | Lightweight 20-zone ISAPI max-temperature CSV logger |
| `20S9P_DATA_READ.py` | BMS Logger | Standalone DALY BMS UART reader (`0x90` summary, `0x92` NTC temps, `0x95` cell voltages) |
| `kkk.py` | Simulation | 6S2P (10.4Ah / 5A) CC-CV charging profile synthesizer and curve plotter |
| `grape_make.py` | Visualization | Automated KPI panel generator for charge/discharge efficiency, load step drop, and cycle retention |

## Environment & Dependencies
- Python 3.10+
- `requests`, `pyserial`, `numpy`, `pandas`, `matplotlib`

```bash
pip install requests pyserial numpy pandas matplotlib
