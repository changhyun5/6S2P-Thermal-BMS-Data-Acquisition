"""Integrated 1Hz Data Logger:
1) HIKMICRO QF310 12-zone max temperatures (ISAPI)
2) HIKMICRO QF310 radiometric JPEG (+ optional raw .bin)
3) DALY 6S BMS pack summary, NTC temps, and 6 group voltages (UART)
"""
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import math
import os
from getpass import getpass
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import requests
from requests.auth import HTTPDigestAuth
import serial
import serial.tools.list_ports

# ==========================================
# 사용자 설정 영역
# ==========================================
PROJECT_DIR = Path(__file__).resolve().parent
LOG_DIR = PROJECT_DIR / "logs"

# 1) 공통 주기 설정
POLL_INTERVAL = 3.0           # 전체 기록 주기 (초)

# 2) HIKMICRO 열화상 카메라 설정
CAM_HOST = "192.168.0.200"
CAM_USER = "admin"
CAM_PASS = "ceno#2026"  # 미설정 시 실행할 때 입력
CAM_CHANNEL = 1
CAM_SESSION_ID = 1
SAVE_IMAGES = True            # 방사측정 JPEG 저장 여부
SAVE_RADIOMETRIC_BIN = True  # 픽셀별 원본 온도 바이너리(.bin) 저장 여부
IMAGE_EVERY_N_SEC = 1         # 이미지 저장 간격 (1이면 매 초)

# 3) DALY BMS 설정
COM_PORT = "COM10"             # 장치 관리자에서 확인된 포트 번호로 수정
BAUD_RATE = 9600
NUM_CELLS = 6                 # BMS 직렬 그룹 개수
NUM_IR_ZONES = 12             # 실제 셀 개수
RUN_LABEL = "discharge_test"  # 본 실험에서는 cycle01 등으로 변경
CURRENT_DEADBAND_A = 0.2      # 휴지 판정용 (안전 보호값 아님)
CHARGE_CURRENT_SIGN = 1       # 실제 장비와 부호 일치 여부 확인
# ==========================================

TEMP_URLS = [
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/{CAM_SESSION_ID}/rulesTemperatureInfo?format=json",
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/{CAM_SESSION_ID}/rulesTemperatureInfo",
]

RADIOMETRIC_URLS = [
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/jpegPicWithAppendData?format=json",
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/jpegPicWithAppendData",
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/{CAM_SESSION_ID}/jpegPicWithAppendData?format=json",
]


# ------------------------------------------
# [파트 A] HIKMICRO 열화상 카메라 함수
# ------------------------------------------
def extract_from_json(obj) -> dict[int, float]:
    found = {}

    def walk(item):
        if isinstance(item, dict):
            if "id" in item and "maxTemperature" in item:
                try:
                    index = int(item["id"])
                    value = float(item["maxTemperature"])
                    if 1 <= index <= NUM_IR_ZONES and math.isfinite(value):
                        found[index] = value
                except (ValueError, TypeError):
                    pass
            for value in item.values():
                walk(value)
        elif isinstance(item, list):
            for value in item:
                walk(value)

    walk(obj)
    return found


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def extract_from_xml(payload: bytes) -> dict[int, float]:
    root = ET.fromstring(payload)
    found = {}
    for elem in root.iter():
        if local_name(elem.tag) != "ThermometryRulesTemperatureInfo":
            continue
        values = {local_name(child.tag): child.text for child in elem}
        if "id" not in values or "maxTemperature" not in values:
            continue
        try:
            index = int(values["id"])
            value = float(values["maxTemperature"])
            if 1 <= index <= NUM_IR_ZONES and math.isfinite(value):
                found[index] = value
        except (TypeError, ValueError):
            pass
    return found


def fetch_thermal_zones(session: requests.Session, auth: HTTPDigestAuth) -> dict[int, float]:
    failures = []
    for url in TEMP_URLS:
        try:
            res = session.get(
                url,
                auth=auth,
                timeout=2.5,
                headers={"Accept": "application/json, application/xml"},
                allow_redirects=False,
            )
            if res.status_code != 200:
                failures.append(f"HTTP {res.status_code}")
                continue
            body = res.content.lstrip()
            if body.startswith((b"{", b"[")):
                data = extract_from_json(res.json())
            elif body.startswith(b"<") or body.startswith(b"\xef\xbb\xbf<"):
                data = extract_from_xml(res.content)
            else:
                failures.append("알 수 없는 응답 형식")
                continue
            if data:
                return data
            failures.append("데이터 없음")
        except (requests.RequestException, json.JSONDecodeError, ET.ParseError) as exc:
            failures.append(str(exc))
    raise RuntimeError("; ".join(failures))


def parse_radiometric_response(res: requests.Response):
    content = res.content
    ctype = res.headers.get("Content-Type", "")

    if content.startswith(b"\xff\xd8"):
        eoi = content.find(b"\xff\xd9")
        if eoi != -1:
            return content[: eoi + 2], content[eoi + 2 :]
        return content, b""

    boundary_match = re.search(r"boundary=([^\s;]+)", ctype, re.IGNORECASE)
    if boundary_match:
        boundary = boundary_match.group(1).strip('"').encode("ascii", errors="ignore")
        parts = content.split(b"--" + boundary)
        jpeg_bytes = None
        append_bytes = b""
        for part in parts:
            if b"\r\n\r\n" not in part:
                continue
            header_raw, body = part.split(b"\r\n\r\n", 1)
            if body.endswith(b"\r\n"):
                body = body[:-2]  # MIME 구분자 앞 CRLF만 제거
            if body.startswith(b"\xff\xd8") or b"image/jpeg" in header_raw.lower():
                jpeg_bytes = body
            elif b"application/octet-stream" in header_raw.lower():
                append_bytes = body
        if jpeg_bytes:
            return jpeg_bytes, append_bytes

    soi = content.find(b"\xff\xd8")
    eoi = content.rfind(b"\xff\xd9")
    if soi != -1 and eoi != -1 and eoi > soi:
        return content[soi : eoi + 2], content[eoi + 2 :]

    return None, b""


def detect_radiometric_url(session: requests.Session, auth: HTTPDigestAuth) -> str | None:
    for url in RADIOMETRIC_URLS:
        try:
            res = session.get(url, auth=auth, timeout=3.0, allow_redirects=False)
            if res.status_code == 200:
                jpeg_bytes, _ = parse_radiometric_response(res)
                if jpeg_bytes and jpeg_bytes.startswith(b"\xff\xd8"):
                    return url
        except requests.RequestException:
            continue
    return None


def fetch_radiometric(session: requests.Session, auth: HTTPDigestAuth, rad_url: str):
    res = session.get(rad_url, auth=auth, timeout=3.0, allow_redirects=False)
    if res.status_code != 200:
        raise RuntimeError(f"HTTP {res.status_code}")
    jpeg_bytes, append_bytes = parse_radiometric_response(res)
    if not jpeg_bytes:
        raise RuntimeError("JPEG 파싱 실패")
    return jpeg_bytes, append_bytes


def poll_camera_bundle(
    session: requests.Session,
    auth: HTTPDigestAuth,
    rad_url: str | None,
    save_img_now: bool,
    image_dir: Path,
    file_ts: str,
) -> dict:
    """열화상 구역 온도 + 방사측정 이미지를 함께 수집"""
    result = {"zones": {}, "image_file": "", "bin_file": "", "roi_time": "", "image_time": "", "error": None}
    try:
        result["zones"] = fetch_thermal_zones(session, auth)
        result["roi_time"] = timestamp()
    except RuntimeError as e:
        result["error"] = f"온도오류({e})"

    if rad_url and save_img_now:
        try:
            jpeg_bytes, append_bytes = fetch_radiometric(session, auth, rad_url)
            result["image_time"] = timestamp()
            img_name = f"radiometric_{file_ts}.jpg"
            (image_dir / img_name).write_bytes(jpeg_bytes)
            result["image_file"] = img_name
            if SAVE_RADIOMETRIC_BIN and append_bytes:
                bin_name = f"radiometric_{file_ts}.bin"
                (image_dir / bin_name).write_bytes(append_bytes)
                result["bin_file"] = bin_name
        except (RuntimeError, requests.RequestException, OSError) as e:
            err_msg = f"이미지오류({e})"
            result["error"] = f"{result['error']}, {err_msg}" if result["error"] else err_msg

    return result


# ------------------------------------------
# [파트 B] DALY BMS UART 함수
# ------------------------------------------
def timestamp():
    return datetime.now().isoformat(sep=" ", timespec="milliseconds")

def list_available_ports():
    ports = list(serial.tools.list_ports.comports())
    if not ports:
        print("[알림] 현재 감지된 COM 포트가 없습니다. USB-UART 케이블 연결을 확인하세요.")
    else:
        print("=== 감지된 COM 포트 목록 ===")
        for p in ports:
            print(f" - {p.device}: {p.description}")
        print("============================\n")


def build_daly_request(cmd_id: int) -> bytes:
    frame = bytearray([
        0xA5, 0x40, cmd_id, 0x08,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00
    ])
    frame.append(sum(frame) & 0xFF)
    return bytes(frame)


def read_frame(ser: serial.Serial, expected_cmd: int, timeout: float = 0.35) -> bytes | None:
    deadline = time.monotonic() + timeout
    buf = bytearray()
    while time.monotonic() < deadline:
        if ser.in_waiting:
            buf.extend(ser.read(ser.in_waiting))
            while len(buf) >= 13:
                if buf[0] == 0xA5 and buf[1] == 0x01 and buf[2] == expected_cmd:
                    packet = bytes(buf[:13])
                    if (sum(packet[:12]) & 0xFF) == packet[12]:
                        return packet
                    del buf[0]
                else:
                    del buf[0]
        time.sleep(0.005)
    return None


def query_pack_summary(ser: serial.Serial) -> dict:
    ser.reset_input_buffer()
    ser.write(build_daly_request(0x90))
    pkt = read_frame(ser, 0x90)
    if not pkt:
        return {}
    total_v = int.from_bytes(pkt[4:6], "big") * 0.1
    raw_curr = int.from_bytes(pkt[8:10], "big")
    current_a = round((raw_curr - 30000) * 0.1, 2)
    soc = round(int.from_bytes(pkt[10:12], "big") * 0.1, 1)
    return {"total_v": round(total_v, 2), "current_a": current_a, "soc": soc}


def query_temperatures(ser: serial.Serial) -> list[int]:
    ser.reset_input_buffer()
    ser.write(build_daly_request(0x92))
    pkt = read_frame(ser, 0x92)
    if not pkt:
        return []
    return [pkt[4] - 40, pkt[6] - 40]


def query_cell_voltages(ser: serial.Serial, num_cells: int = NUM_CELLS) -> list[float | None]:
    ser.reset_input_buffer()
    ser.write(build_daly_request(0x95))
    frames_needed = (num_cells + 2) // 3
    cells = [None] * num_cells
    deadline = time.monotonic() + 0.6
    buf = bytearray()
    received_frames = set()

    while time.monotonic() < deadline and len(received_frames) < frames_needed:
        if ser.in_waiting:
            buf.extend(ser.read(ser.in_waiting))
            while len(buf) >= 13:
                if buf[0] == 0xA5 and buf[1] == 0x01 and buf[2] == 0x95:
                    pkt = bytes(buf[:13])
                    del buf[:13]
                    if (sum(pkt[:12]) & 0xFF) == pkt[12]:
                        frame_no = pkt[4]
                        if not 1 <= frame_no <= frames_needed:
                            continue
                        for i in range(3):
                            cell_idx = (frame_no - 1) * 3 + i
                            if 0 <= cell_idx < num_cells:
                                mv = int.from_bytes(pkt[5 + i * 2 : 7 + i * 2], "big")
                                if 0 < mv < 0xFFFF:
                                    cells[cell_idx] = round(mv / 1000.0, 4)
                        received_frames.add(frame_no)
                else:
                    del buf[0]
        time.sleep(0.005)
    return cells


def poll_bms_bundle(ser: serial.Serial | None, num_cells: int) -> dict:
    """부분 수신도 보존하고 누락 값은 공란으로 기록."""
    result = {"summary": {}, "cells": [None] * num_cells, "temps": [],
              "summary_time": "", "group_time": "", "ntc_time": "", "error": ""}
    if ser is None:
        result["error"] = "BMS 포트 미연결"
        return result
    errors = []
    for key, time_key, fn in [
        ("summary", "summary_time", lambda: query_pack_summary(ser)),
        ("temps", "ntc_time", lambda: query_temperatures(ser)),
        ("cells", "group_time", lambda: query_cell_voltages(ser, num_cells)),
    ]:
        try:
            result[key] = fn()
            if result[key] and (key != "cells" or any(v is not None for v in result[key])):
                result[time_key] = timestamp()
            else:
                errors.append(key + " 미수신")
        except (serial.SerialException, OSError) as exc:
            errors.append(f"{key}: {exc}")
    result["error"] = "; ".join(errors)
    return result


def mode_from_current(current):
    if current is None:
        return "Unknown"
    if abs(current) <= CURRENT_DEADBAND_A:
        return "Rest"
    return "Charge" if current * CHARGE_CURRENT_SIGN > 0 else "Discharge"


# ------------------------------------------
# [파트 C] 통합 실행 루프
# ------------------------------------------
def main():
    list_available_ports()
    session_ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    run_dir = LOG_DIR / f"6S2P_{RUN_LABEL}_{session_ts}"
    image_dir = run_dir / "thermal_images"
    image_dir.mkdir(parents=True, exist_ok=True)
    csv_path = run_dir / "integrated_6S2P.csv"
    auth = HTTPDigestAuth(CAM_USER, CAM_PASS or getpass("카메라 비밀번호: "))
    cam_session = requests.Session()
    ser = None
    try:
        try:
            zones = fetch_thermal_zones(cam_session, auth)
            print(f"[카메라] ROI {len(zones)}/{NUM_IR_ZONES}, IDs={sorted(zones)}")
        except RuntimeError as exc:
            print(f"[카메라 경고] {exc}")
        rad_url = detect_radiometric_url(cam_session, auth) if SAVE_IMAGES else None
        if SAVE_IMAGES and not rad_url:
            print("[카메라 경고] 이미지 API 미감지. ROI 기록은 계속합니다.")
        elif rad_url:
            print("[카메라] 이미지 API 연결 성공")
        try:
            ser = serial.Serial(COM_PORT, BAUD_RATE, timeout=0.4, write_timeout=0.4)
            print(f"[BMS] {COM_PORT} 연결 성공")
        except serial.SerialException as exc:
            print(f"[BMS 경고] {exc}")
        # 카메라 설정값은 실험자가 적용한 값의 기록이며 API 설정/검증은 하지 않음.
        metadata = {
            "run_label": RUN_LABEL, "pack": "6S2P", "nominal_capacity_Ah": 10,
            "camera_model": "HM-TD2038T-4/Q", "distance_m_nominal": 0.30,
            "emissivity_nominal": 0.93, "reflective_temperature_enabled_nominal": False,
            "roi_to_group": {str(i): (i + 1) // 2 for i in range(1, 13)},
            "target_interval_s": POLL_INTERVAL, "charge_current_sign_assumed": CHARGE_CURRENT_SIGN,
            "notes": "Camera settings manually applied; verify all 12 ROIs. BIN payload format unverified."
        }
        (run_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
        headers = (
            ["Timestamp", "Elapsed_s", "Mode", "Image_File", "BIN_File"]
            + ["Total_V", "Current_A", "SOC_%", "Max_V", "Min_V", "Diff_mV", "BMS_Max_T_C", "BMS_Min_T_C"]
            + [f"Group_{i:02d}_V" for i in range(1, NUM_CELLS + 1)]
            + [f"IR_ID{i:02d}_max_C" for i in range(1, NUM_IR_ZONES + 1)]
            + [f"Pair_{i:02d}_Delta_T_C" for i in range(1, NUM_CELLS + 1)]
            + ["IR_Max_ID", "IR_Max_T_C", "IR_Min_T_C", "IR_Diff_T_C",
               "BMS_Summary_Received_At", "BMS_NTC_Received_At", "BMS_Group_Received_At",
               "ROI_Received_At", "Image_Received_At", "BMS_Group_Count", "ROI_Count",
               "BMS_OK", "ROI_OK", "Image_OK", "BIN_OK", "Acquisition_s", "BMS_Error", "Camera_Error"]
        )
        print(f"저장 경로: {run_dir}\n목표 1초 주기 (Ctrl+C로 종료)")
        start = time.monotonic()
        step = 0
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f, ThreadPoolExecutor(max_workers=2) as executor:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            f.flush()
            while True:
                loop_start = time.monotonic()
                now = datetime.now()
                file_ts = now.strftime("%Y%m%d_%H%M%S_%f") + f"_{step:06d}"
                save_now = bool(rad_url and step % IMAGE_EVERY_N_SEC == 0)
                fut_cam = executor.submit(poll_camera_bundle, cam_session, auth, rad_url, save_now, image_dir, file_ts)
                fut_bms = executor.submit(poll_bms_bundle, ser, NUM_CELLS)
                cam = fut_cam.result()
                bms = fut_bms.result()
                summary, cells, temps = bms["summary"], bms["cells"], bms["temps"]
                zones = cam["zones"]
                valid = [v for v in cells if v is not None]
                full_groups = len(valid) == NUM_CELLS
                full_roi = len(zones) == NUM_IR_ZONES
                bms_ok = bool(summary) and full_groups and len(temps) >= 2
                mode = mode_from_current(summary.get("current_a"))
                row = {
                    "Timestamp": now.isoformat(sep=" ", timespec="milliseconds"),
                    "Elapsed_s": round(loop_start-start, 3), "Mode": mode,
                    "Image_File": f"thermal_images/{cam['image_file']}" if cam['image_file'] else "",
                    "BIN_File": f"thermal_images/{cam['bin_file']}" if cam['bin_file'] else "",
                    "Total_V": summary.get("total_v"), "Current_A": summary.get("current_a"), "SOC_%": summary.get("soc"),
                    "Max_V": max(valid) if full_groups else None, "Min_V": min(valid) if full_groups else None,
                    "Diff_mV": round((max(valid)-min(valid))*1000, 1) if full_groups else None,
                    "BMS_Max_T_C": temps[0] if len(temps) >= 1 else None,
                    "BMS_Min_T_C": temps[1] if len(temps) >= 2 else None,
                    "IR_Max_ID": max(zones, key=zones.get) if full_roi else None,
                    "IR_Max_T_C": max(zones.values()) if full_roi else None,
                    "IR_Min_T_C": min(zones.values()) if full_roi else None,
                    "IR_Diff_T_C": round(max(zones.values())-min(zones.values()), 3) if full_roi else None,
                    "BMS_Summary_Received_At": bms["summary_time"], "BMS_NTC_Received_At": bms["ntc_time"],
                    "BMS_Group_Received_At": bms["group_time"], "ROI_Received_At": cam["roi_time"],
                    "Image_Received_At": cam["image_time"], "BMS_Group_Count": len(valid), "ROI_Count": len(zones),
                    "BMS_OK": int(bms_ok), "ROI_OK": int(full_roi),
                    "Image_OK": int(bool(cam["image_file"])) if SAVE_IMAGES and (save_now or not rad_url) else None,
                    "BIN_OK": int(bool(cam["bin_file"])) if SAVE_RADIOMETRIC_BIN and SAVE_IMAGES and (save_now or not rad_url) else None,
                    "Acquisition_s": round(time.monotonic()-loop_start, 3), "BMS_Error": bms["error"], "Camera_Error": cam["error"] or ""
                }
                for i, v in enumerate(cells, 1):
                    row[f"Group_{i:02d}_V"] = v
                for i in range(1, NUM_IR_ZONES+1):
                    row[f"IR_ID{i:02d}_max_C"] = zones.get(i)
                for i in range(1, NUM_CELLS+1):
                    a, b = 2*i-1, 2*i
                    row[f"Pair_{i:02d}_Delta_T_C"] = round(zones[a]-zones[b], 3) if a in zones and b in zones else None
                writer.writerow(row)
                f.flush()
                peak = f"ID{row['IR_Max_ID']:02d} {row['IR_Max_T_C']:.2f}C" if full_roi else "--"
                print(f"[{row['Timestamp']}] {mode} V={row['Total_V']} I={row['Current_A']}A SOC={row['SOC_%']}% "
                      f"BMS={len(valid)}/{NUM_CELLS} NTC={'OK' if len(temps)>=2 else 'MISS'} "
                      f"IR={len(zones)}/{NUM_IR_ZONES} Peak={peak} "
                      f"JPG={'OK' if cam['image_file'] else '--'} BIN={'OK' if cam['bin_file'] else '--'} "
                      f"dt={row['Acquisition_s']:.3f}s", flush=True)
                if not bms_ok or not full_roi or cam["error"]:
                    print(f"  [수신 확인] BMS={bms['error'] or '-'} / Camera={cam['error'] or '-'}", flush=True)
                step += 1
                time.sleep(max(0, POLL_INTERVAL-(time.monotonic()-loop_start)))
    except KeyboardInterrupt:
        print(f"\n기록 종료: {run_dir}")
    finally:
        cam_session.close()
        if ser and ser.is_open:
            ser.close()


if __name__ == "__main__":
    main()
