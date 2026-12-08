"""Integrated 1Hz Data Logger:
1) HIKMICRO QF310 20-zone max temperatures (ISAPI)
2) HIKMICRO QF310 radiometric JPEG (+ optional raw .bin)
3) DALY 20S BMS pack summary, NTC temps, and 20 cell voltages (UART)
"""
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import math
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
PROJECT_DIR = Path(r"C:\Users\CENOTech\PycharmProjects\PythonProject29")
LOG_DIR = PROJECT_DIR / "logs"

# 1) 공통 주기 설정
POLL_INTERVAL = 1.0           # 전체 기록 주기 (초)

# 2) HIKMICRO 열화상 카메라 설정
CAM_HOST = "192.168.0.200"
CAM_USER = "admin"
CAM_PASS = "ceno#2026"
CAM_CHANNEL = 1
CAM_SESSION_ID = 1
SAVE_IMAGES = True            # 방사측정 JPEG 저장 여부
SAVE_RADIOMETRIC_BIN = False  # 픽셀별 원본 온도 바이너리(.bin) 저장 여부
IMAGE_EVERY_N_SEC = 1         # 이미지 저장 간격 (1이면 매 초)

# 3) DALY BMS 설정
COM_PORT = "COM3"             # 장치 관리자에서 확인된 포트 번호로 수정
BAUD_RATE = 9600
NUM_CELLS = 20                # 20S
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
                    if 1 <= index <= 20 and math.isfinite(value):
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
            if 1 <= index <= 20 and math.isfinite(value):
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
            body = body.rstrip(b"\r\n")
            if body.endswith(b"--"):
                body = body[:-2].rstrip(b"\r\n")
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
    result = {"zones": {}, "image_file": "", "error": None}
    try:
        result["zones"] = fetch_thermal_zones(session, auth)
    except RuntimeError as e:
        result["error"] = f"온도오류({e})"

    if rad_url and save_img_now:
        try:
            jpeg_bytes, append_bytes = fetch_radiometric(session, auth, rad_url)
            img_name = f"radiometric_{file_ts}.jpg"
            (image_dir / img_name).write_bytes(jpeg_bytes)
            if SAVE_RADIOMETRIC_BIN and append_bytes:
                (image_dir / f"radiometric_{file_ts}.bin").write_bytes(append_bytes)
            result["image_file"] = img_name
        except RuntimeError as e:
            err_msg = f"이미지오류({e})"
            result["error"] = f"{result['error']}, {err_msg}" if result["error"] else err_msg

    return result


# ------------------------------------------
# [파트 B] DALY BMS UART 함수
# ------------------------------------------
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
    deadline = time.time() + timeout
    buf = bytearray()
    while time.time() < deadline:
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


def query_cell_voltages(ser: serial.Serial, num_cells: int = 20) -> list[float]:
    ser.reset_input_buffer()
    ser.write(build_daly_request(0x95))
    frames_needed = (num_cells + 2) // 3
    cells = [0.0] * num_cells
    deadline = time.time() + 0.6
    buf = bytearray()
    received_frames = 0

    while time.time() < deadline and received_frames < frames_needed:
        if ser.in_waiting:
            buf.extend(ser.read(ser.in_waiting))
            while len(buf) >= 13:
                if buf[0] == 0xA5 and buf[1] == 0x01 and buf[2] == 0x95:
                    pkt = bytes(buf[:13])
                    del buf[:13]
                    if (sum(pkt[:12]) & 0xFF) == pkt[12]:
                        frame_no = pkt[4]
                        if frame_no == 0xFF:
                            break
                        for i in range(3):
                            cell_idx = (frame_no - 1) * 3 + i
                            if cell_idx < num_cells:
                                mv = int.from_bytes(pkt[5 + i * 2 : 7 + i * 2], "big")
                                cells[cell_idx] = round(mv / 1000.0, 4)
                        received_frames += 1
                else:
                    del buf[0]
        time.sleep(0.005)
    return cells


def poll_bms_bundle(ser: serial.Serial | None, num_cells: int) -> dict:
    """BMS 총전압/전류/SOC + NTC 온도 + 20개 셀 전압 일괄 조회"""
    if ser is None:
        return {"ok": False}

    summary = query_pack_summary(ser)
    temps = query_temperatures(ser)
    cells = query_cell_voltages(ser, num_cells)

    if summary and any(v > 0 for v in cells):
        valid_cells = [v for v in cells if v > 0]
        max_v = max(valid_cells)
        min_v = min(valid_cells)
        diff_mv = round((max_v - min_v) * 1000, 1)
        return {
            "ok": True,
            "total_v": summary["total_v"],
            "current_a": summary["current_a"],
            "soc": summary["soc"],
            "max_v": max_v,
            "min_v": min_v,
            "diff_mv": diff_mv,
            "max_t": temps[0] if len(temps) >= 1 else "",
            "min_t": temps[1] if len(temps) >= 2 else "",
            "cells": cells,
        }
    return {"ok": False}


# ------------------------------------------
# [파트 C] 통합 실행 루프
# ------------------------------------------
def main():
    list_available_ports()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    session_ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = LOG_DIR / f"integrated_20S_log_{session_ts}.csv"
    image_dir = LOG_DIR / f"radiometric_{session_ts}"

    # 1) 열화상 카메라 사전 연결 확인
    auth = HTTPDigestAuth(CAM_USER, CAM_PASS)
    cam_session = requests.Session()
    try:
        first_zones = fetch_thermal_zones(cam_session, auth)
        print(f"[카메라] 온도 API 연결 성공 ({len(first_zones)}/20개 구역)")
    except RuntimeError as e:
        print(f"[카메라 경고] 온도 API 초기 연결 실패: {e}")

    rad_url = None
    if SAVE_IMAGES:
        rad_url = detect_radiometric_url(cam_session, auth)
        if rad_url:
            image_dir.mkdir(parents=True, exist_ok=True)
            print(f"[카메라] 방사측정 이미지 API 연결 성공 -> {image_dir}")
        else:
            print("[카메라 경고] 방사측정 이미지 엔드포인트 미감지 (이미지 저장 생략)")

    # 2) DALY BMS 사전 연결 확인
    ser = None
    try:
        ser = serial.Serial(COM_PORT, BAUD_RATE, timeout=0.4)
        print(f"[BMS] {COM_PORT} 포트 연결 성공")
    except serial.SerialException as e:
        print(f"[BMS 경고] {COM_PORT} 포트를 열 수 없습니다 ({e}). 카메라 데이터만 우선 기록합니다.")

    # 통합 CSV 헤더: Timestamp + 이미지파일명 + BMS(28열) + 열화상 20구역(20열)
    headers = (
        ["Timestamp", "Image_File"]
        + ["Total_V", "Current_A", "SOC_%", "Max_V", "Min_V", "Diff_mV", "BMS_Max_T_C", "BMS_Min_T_C"]
        + [f"Cell_{i:02d}_V" for i in range(1, NUM_CELLS + 1)]
        + [f"IR_ID{i:02d}_max_C" for i in range(1, 21)]
    )

    print(f"\n통합 CSV 저장 경로: {csv_path}")
    print("1초 주기 동시 기록 시작... (중지: PyCharm 정지 버튼 ■ 또는 Ctrl+C)\n")

    step = 0
    try:
        with (
            open(csv_path, mode="w", newline="", encoding="utf-8-sig") as f,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            writer = csv.writer(f)
            writer.writerow(headers)

            while True:
                loop_start = time.monotonic()
                now_dt = datetime.now()
                now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
                file_ts = now_dt.strftime("%Y%m%d_%H%M%S")
                save_img_now = bool(rad_url and (step % IMAGE_EVERY_N_SEC == 0))

                # 카메라와 BMS를 병렬로 동시 조회
                fut_cam = executor.submit(
                    poll_camera_bundle, cam_session, auth, rad_url, save_img_now, image_dir, file_ts
                )
                fut_bms = executor.submit(poll_bms_bundle, ser, NUM_CELLS)

                cam_data = fut_cam.result()
                bms_data = fut_bms.result()

                # BMS 컬럼 조립
                if bms_data.get("ok"):
                    bms_cols = [
                        bms_data["total_v"],
                        bms_data["current_a"],
                        bms_data["soc"],
                        bms_data["max_v"],
                        bms_data["min_v"],
                        bms_data["diff_mv"],
                        bms_data["max_t"],
                        bms_data["min_t"],
                    ] + bms_data["cells"]
                else:
                    bms_cols = [""] * (8 + NUM_CELLS)

                # 열화상 20구역 컬럼 조립
                zones = cam_data["zones"]
                ir_cols = [zones.get(i, "") for i in range(1, 21)]

                row = [now_str, cam_data["image_file"]] + bms_cols + ir_cols
                writer.writerow(row)
                f.flush()

                # 콘솔 한 줄 상태 출력
                bms_msg = (
                    f"V={bms_data['total_v']:.2f}V I={bms_data['current_a']:.2f}A "
                    f"SOC={bms_data['soc']:.1f}% Diff={bms_data['diff_mv']:.1f}mV NTC={bms_data['max_t']}°C"
                    if bms_data.get("ok")
                    else "BMS=대기/미수신"
                )
                if zones:
                    max_ir_id = max(zones, key=zones.get)
                    ir_msg = f"IR({len(zones)}/20) Peak=ID{max_ir_id:02d}({zones[max_ir_id]}°C)"
                else:
                    ir_msg = f"IR=미수신({cam_data['error']})"

                img_msg = f"IMG={cam_data['image_file']}" if cam_data["image_file"] else ""
                print(f"[{now_str}] {bms_msg} | {ir_msg} {img_msg}".strip())

                step += 1
                elapsed = time.monotonic() - loop_start
                if elapsed < POLL_INTERVAL:
                    time.sleep(POLL_INTERVAL - elapsed)

    except KeyboardInterrupt:
        print(f"\n기록이 종료되었습니다.\n- 통합 CSV: {csv_path}")
        if rad_url:
            print(f"- 방사측정 이미지 폴더: {image_dir}")
    finally:
        cam_session.close()
        if ser and ser.is_open:
            ser.close()


if __name__ == "__main__":
    main()